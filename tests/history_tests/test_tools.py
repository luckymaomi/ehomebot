import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.tools.registry import ToolRegistry
from core.contracts import ConversationKey
from history.contracts import HistoryPage, HistoryRecord
from history.tools import HistoryToolset


KEY = ConversationKey("group", "g1")


def _record(index, text="正文"):
    return HistoryRecord(
        "group",
        "g1",
        "项目群",
        "u1",
        "张三",
        datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=index),
        f"m-{index}",
        0,
        text,
    )


class StaticProvider:
    def __init__(self, records):
        self.records = tuple(records)
        self.calls = []

    def query(self, _conversation, **arguments):
        self.calls.append(arguments)
        return HistoryPage(self.records, False)


class ExportProvider:
    def __init__(self, total):
        self.total = total
        self.calls = 0

    def query(self, _conversation, **arguments):
        self.calls += 1
        page_index = int(arguments.get("before_time", 0))
        start = page_index * 100
        end = min(self.total, start + 100)
        records = tuple(_record(index) for index in range(start, end))
        has_more = end < self.total
        continuation = {
            "before_time": page_index + 1,
            "boundary_message_ids": [],
        } if has_more else {}
        return HistoryPage(
            records,
            has_more,
            continuation,
            server_end=not has_more,
            index_count=len(records),
        )


class HistoryToolTests(unittest.TestCase):
    def test_query_continuation_uses_public_fields_and_keeps_complete_records(self):
        provider = StaticProvider((_record(1, "甲" * 200), _record(2, "乙" * 200), _record(3, "丙" * 200)))
        with tempfile.TemporaryDirectory() as directory:
            registry = ToolRegistry(HistoryToolset(provider, directory, max_result_chars=500).definitions)
            first = json.loads(registry.execute(
                "history_query",
                '{"all_history":true,"limit":50}',
                conversation=KEY,
            ).content)
            second = json.loads(registry.execute(
                "history_query",
                json.dumps(first["continuation_args"], ensure_ascii=False),
                conversation=KEY,
            ).content)

        first_ids = [item["message_id"] for item in first["records"]]
        second_ids = [item["message_id"] for item in second["records"]]
        self.assertTrue(first["has_more"])
        self.assertEqual(set(first_ids).intersection(second_ids), set())
        self.assertEqual(first_ids + second_ids, ["m-1", "m-2", "m-3"])
        self.assertNotIn("cursor", first["continuation_args"])
        self.assertIn("skip_message_ids", first["continuation_args"])

    def test_ndjson_export_streams_5000_records_with_exact_nine_fields(self):
        provider = ExportProvider(5000)
        with tempfile.TemporaryDirectory() as directory:
            registry = ToolRegistry(HistoryToolset(provider, directory).definitions)
            result = json.loads(registry.execute(
                "history_export",
                '{"all_history":true,"format":"ndjson"}',
                conversation=KEY,
            ).content)
            path = Path(result["artifact"]["path"])
            lines = path.read_text(encoding="utf-8").splitlines()
            first = json.loads(lines[0])
        self.assertEqual(len(lines), 5000)
        self.assertEqual(provider.calls, 50)
        self.assertEqual(tuple(first), (
            "conversation_type", "conversation_id", "conversation_title",
            "sender_id", "sender_name", "sent_at", "message_id", "message_type", "text",
        ))

    def test_collect_records_reads_every_page_with_auditable_statistics(self):
        provider = ExportProvider(250)
        progress = []
        with tempfile.TemporaryDirectory() as directory:
            toolset = HistoryToolset(provider, directory)
            collection = toolset.collect_records(KEY, {"all_history": True}, on_page=progress.append)
        self.assertEqual(len(collection.records), 250)
        self.assertEqual(provider.calls, 3)
        self.assertEqual(collection.records[0].message_id, "m-0")
        self.assertEqual(collection.records[-1].message_id, "m-249")
        self.assertEqual((collection.pages, collection.index_count, collection.missing_details, collection.server_end), (3, 250, 0, True))
        self.assertEqual([item.collected_records for item in progress], [100, 200, 250])
        self.assertEqual((progress[0].earliest, progress[-1].latest), (collection.earliest, collection.latest))

    def test_txt_export_writes_readable_messages(self):
        provider = ExportProvider(2)
        with tempfile.TemporaryDirectory() as directory:
            registry = ToolRegistry(HistoryToolset(provider, directory).definitions)
            result = json.loads(registry.execute(
                "history_export",
                '{"all_history":true,"format":"txt"}',
                conversation=KEY,
            ).content)
            content = Path(result["artifact"]["path"]).read_text(encoding="utf-8")
        self.assertIn("张三: 正文", content)
        self.assertEqual(result["artifact"]["messages"], 2)


if __name__ == "__main__":
    unittest.main()
