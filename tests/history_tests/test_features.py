import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from core.contracts import Actor, CanonicalMessage, ConversationKey
from history.contracts import HistoryPage, HistoryRecord
from history.features import CloudHistoryFeatures


NOW = datetime(2026, 9, 8, 12, tzinfo=timezone.utc)
GROUP = ConversationKey("group", "g")


def record(
    message_id: str,
    sender_id: str,
    sender_name: str,
    *,
    message_type: int = 0,
    text: str = "消息",
    seconds: int = 0,
) -> HistoryRecord:
    return HistoryRecord(
        "group",
        "g",
        "测试群",
        sender_id,
        sender_name,
        NOW + timedelta(seconds=seconds),
        message_id,
        message_type,
        text,
    )


class PagedProvider:
    def __init__(self, pages):
        self.pages = tuple(pages)
        self.calls = []

    def query(self, conversation, **arguments):
        self.calls.append((conversation, arguments))
        index = int(arguments.get("before_time", 0))
        records = self.pages[index]
        has_more = index + 1 < len(self.pages)
        return HistoryPage(
            tuple(records),
            has_more,
            {"before_time": index + 1, "boundary_message_ids": []} if has_more else {},
            server_end=not has_more,
            index_count=len(records),
        )


class CloudHistoryFeatureTests(unittest.TestCase):
    def test_activity_reports_use_all_cloud_pages_deduplicate_and_sort_stably(self):
        provider = PagedProvider((
            (
                record("m1", "u1", "甲"),
                record("m2", "u1", "甲"),
                record("m3", "u2", "乙"),
                record("command", "u3", "丙"),
            ),
            (
                record("m3", "u2", "乙"),
                record("m4", "u3", "丙"),
                record("recall", "u2", "乙", message_type=50),
            ),
        ))
        feature = CloudHistoryFeatures(provider, stats_days=7, clock=lambda: NOW)

        dragon = feature.activity_report(GROUP, descending=True, exclude_message_id="command")
        diving = feature.activity_report(GROUP, descending=False, exclude_message_id="command")

        self.assertEqual(dragon, "近7天龙王榜：\n1. 甲：2条\n2. 丙：1条\n3. 乙：1条")
        self.assertEqual(diving, "近7天潜水榜：\n1. 丙：1条\n2. 乙：1条\n3. 甲：2条")
        first_call = provider.calls[0][1]
        self.assertEqual(first_call["limit"], 100)
        self.assertEqual(first_call["start"], NOW + timedelta(seconds=1) - timedelta(days=7))
        self.assertEqual(first_call["end"], NOW + timedelta(seconds=1))

    def test_activity_report_only_supports_groups_and_handles_empty_history(self):
        feature = CloudHistoryFeatures(PagedProvider(((),)), clock=lambda: NOW)
        self.assertEqual(feature.activity_report(GROUP, descending=True), "近7天龙王榜：暂无发言记录。")
        with self.assertRaisesRegex(ValueError, "只支持群会话"):
            feature.activity_report(ConversationKey("personal", "p"), descending=True)

    def test_recall_retries_cloud_and_uses_original_sender_and_text(self):
        source = record("source", "u1", "张三", text="原文", seconds=-10)
        recall_text = json.dumps({
            "type": "recall",
            "source_message_id": "source",
            "source_message_type": 0,
            "source_text": "云端原文",
            "source_sender_id": "u1",
        }, ensure_ascii=False, separators=(",", ":"))
        recall = record("recall", "u1", "张三", message_type=50, text=recall_text)

        class DelayedProvider:
            def __init__(self):
                self.calls = 0

            def query(self, _conversation, **_arguments):
                self.calls += 1
                return HistoryPage((recall,) if self.calls >= 2 else (source,), False)

        provider = DelayedProvider()
        sleeps = []
        feature = CloudHistoryFeatures(
            provider,
            recall_attempts=3,
            recall_retry_seconds=0.25,
            clock=lambda: NOW,
            sleep=sleeps.append,
        )
        event = CanonicalMessage(
            "recall",
            GROUP,
            Actor("u1", "张三"),
            "inbound",
            "remote",
            message_type="50",
            sent_at=NOW,
        )

        recovered = feature.recover_recall(event)

        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.sender_id, "u1")
        self.assertEqual(recovered.sender_name, "张三")
        self.assertEqual(recovered.source_text, "云端原文")
        self.assertEqual(recovered.recall_message_id, "recall")
        self.assertEqual(recovered.notice, "检测到 张三 撤回了一条消息，内容为：云端原文。撤回无效，已截图保存")
        self.assertEqual(provider.calls, 2)
        self.assertEqual(sleeps, [0.25])
        self.assertIsNone(feature.recover_recall(event))

    def test_recall_fallback_only_uses_nearby_event_from_same_sender(self):
        payload = lambda source: json.dumps({
            "type": "recall", "source_message_id": source,
            "source_message_type": 0, "source_text": source,
        }, separators=(",", ":"))
        records = (
            record("other", "u2", "乙", message_type=50, text=payload("wrong"), seconds=1),
            record("near", "u1", "甲", message_type=50, text=payload("right"), seconds=2),
        )
        feature = CloudHistoryFeatures(PagedProvider((records,)), clock=lambda: NOW)
        event = CanonicalMessage(
            "event-id",
            GROUP,
            Actor("u1", "甲"),
            "inbound",
            "remote",
            message_type="50",
            sent_at=NOW,
        )

        recovered = feature.recover_recall(event)

        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.source_message_id, "right")

    def test_recall_pages_cloud_history_when_source_is_not_on_latest_page(self):
        recall = record(
            "recall",
            "u1",
            "甲",
            message_type=50,
            text=json.dumps({"type": "recall", "source_message_id": "source"}),
        )
        source = record("source", "u2", "乙", message_type=1, text='{"type":"image"}', seconds=-30)
        provider = PagedProvider(((recall,), (source,)))
        feature = CloudHistoryFeatures(provider, recall_attempts=1, clock=lambda: NOW)
        event = CanonicalMessage(
            "recall",
            GROUP,
            Actor("u1", "甲"),
            "inbound",
            "remote",
            message_type="50",
            sent_at=NOW,
        )

        recovered = feature.recover_recall(event)

        self.assertIsNotNone(recovered)
        self.assertEqual(recovered.source_message_type, 1)
        self.assertEqual(recovered.source_text, '{"type":"image"}')
        self.assertEqual((recovered.sender_id, recovered.sender_name), ("u2", "乙"))
        self.assertEqual(len(provider.calls), 3)

    def test_recall_retries_transient_cloud_errors(self):
        recall = record(
            "recall",
            "u1",
            "甲",
            message_type=50,
            text=json.dumps({
                "type": "recall",
                "source_message_id": "source",
                "source_message_type": 0,
                "source_text": "原文",
            }),
        )

        class TransientProvider:
            def __init__(self):
                self.calls = 0

            def query(self, _conversation, **_arguments):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("云端尚未就绪")
                return HistoryPage((recall,), False)

        provider = TransientProvider()
        sleeps = []
        feature = CloudHistoryFeatures(
            provider,
            recall_attempts=2,
            recall_retry_seconds=0.5,
            clock=lambda: NOW,
            sleep=sleeps.append,
        )
        event = CanonicalMessage(
            "recall",
            GROUP,
            Actor("u1", "甲"),
            "inbound",
            "remote",
            message_type="50",
            sent_at=NOW,
        )

        recovered = feature.recover_recall(event)

        self.assertIsNotNone(recovered)
        self.assertEqual(provider.calls, 2)
        self.assertEqual(sleeps, [0.5])


if __name__ == "__main__":
    unittest.main()
