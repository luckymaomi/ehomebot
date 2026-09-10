import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from channels.fake import CallbackOutboundSender
from ai.contracts import ProviderResponse, ToolCall
from core.contracts import Attachment, ConversationKey, DeliveryResult
from features.content import ContentProviderError
from features.registry import EntertainmentRegistry
from policy.config import AllowlistEntry, KeywordRule
from tests.support.runtime_factory import make_message, make_runtime
from ai.providers.fake import FakeAIProvider
from history.contracts import HistoryPage, HistoryRecord
from history.features import RecallResult
from universal_query.contracts import UniversalQueryResult


class FakeContentProvider:
    def __init__(self, value: str):
        self.value, self.calls = value, 0

    def fetch(self) -> str:
        self.calls += 1
        return self.value


class ParameterizedContentProvider(FakeContentProvider):
    def __init__(self, value: str):
        super().__init__(value)
        self.arguments = []

    def fetch_for(self, argument: str) -> str:
        self.calls += 1
        self.arguments.append(argument)
        return f"{self.value}：{argument}"


class FailingContentProvider:
    def __init__(self, message: str):
        self.message, self.calls = message, 0

    def fetch(self) -> str:
        self.calls += 1
        raise ContentProviderError(self.message)


class RecordingHistoryProvider:
    def __init__(self, *, error: Exception | None = None):
        self.error = error
        self.calls = []

    def query(self, conversation, **arguments):
        self.calls.append((conversation, arguments))
        if self.error is not None:
            raise self.error
        return HistoryPage((), False)


class PagedHistoryProvider:
    def __init__(self, records, *, page_size=2):
        self.records = tuple(records)
        self.page_size = page_size
        self.calls = []

    def query(self, conversation, **arguments):
        self.calls.append((conversation, arguments))
        page_index = int(arguments.get("before_time", 0))
        start = page_index * self.page_size
        page_records = self.records[start:start + self.page_size]
        has_more = start + self.page_size < len(self.records)
        continuation = {"before_time": page_index + 1, "boundary_message_ids": []} if has_more else {}
        return HistoryPage(
            page_records,
            has_more,
            continuation,
            server_end=not has_more,
            index_count=len(page_records),
        )


class RecordingHistoryFeatures:
    def __init__(self, *, report="统计结果", recovered=None, error=None):
        self.report = report
        self.recovered = recovered
        self.error = error
        self.activity_calls = []
        self.recall_calls = []

    def activity_report(self, conversation, **arguments):
        self.activity_calls.append((conversation, arguments))
        if self.error:
            raise self.error
        return self.report

    def recover_recall(self, message):
        self.recall_calls.append(message)
        if self.error:
            raise self.error
        return self.recovered


def _history_record(index: int, text: str) -> HistoryRecord:
    return HistoryRecord(
        "personal",
        "p",
        "测试会话",
        "u",
        "测试用户",
        datetime(2026, 9, 1, tzinfo=timezone.utc) + timedelta(minutes=index),
        f"history-{index}",
        0,
        text,
    )


class RuntimeTests(unittest.TestCase):
    def test_history_commands_can_be_disabled_without_cloud_queries(self):
        features = RecordingHistoryFeatures()
        history = RecordingHistoryProvider()
        runtime, fake, sender = make_runtime(
            self,
            history=history,
            history_features=features,
            runtime_options={"history_enabled": False},
        )

        summary = runtime.handle(make_message("history-disabled-summary", ConversationKey("personal", "p"), "总结 3天"))
        group_summary = runtime.handle(make_message("history-disabled-group-summary", ConversationKey("group", "g"), "总结 3天"))
        stats = runtime.handle(make_message("history-disabled-stats", ConversationKey("group", "g"), "龙王统计"))

        self.assertEqual(summary.route, "summary")
        self.assertEqual(summary.replies, ("历史功能已关闭。",))
        self.assertEqual(group_summary.route, "summary")
        self.assertEqual(group_summary.replies, ("历史功能已关闭。",))
        self.assertEqual(stats.route, "group_activity")
        self.assertEqual(stats.replies, ("历史功能已关闭。",))
        self.assertEqual(history.calls, [])
        self.assertEqual(features.activity_calls, [])
        self.assertEqual(fake.requests, [])
        self.assertEqual([item.text for item in sender.requests], ["历史功能已关闭。", "历史功能已关闭。", "历史功能已关闭。"])

    def test_history_switch_does_not_disable_anti_recall(self):
        recovered = RecallResult("u1", "张三", "source", 0, "云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        qinghua = FakeContentProvider("撤回后情话")
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            qinghua_provider=qinghua,
            runtime_options={"history_enabled": False, "anti_recall_enabled": True},
        )

        result = runtime.handle(make_message(
            "history-disabled-recall",
            ConversationKey("group", "g"),
            "",
            sender="bot",
            origin="operator",
            message_type="50",
        ))

        self.assertEqual(result.route, "anti_recall")
        self.assertEqual(len(features.recall_calls), 1)
        self.assertEqual(qinghua.calls, 1)
        self.assertEqual(len(sender.requests), 2)
        self.assertEqual(fake.requests, [])

    def test_entertainment_can_be_disabled_without_provider_or_ai(self):
        diary = FakeContentProvider("不应返回")
        runtime, fake, sender = make_runtime(
            self,
            entertainment=EntertainmentRegistry.default({"love_diary": diary}),
            runtime_options={"entertainment_enabled": False},
        )

        result = runtime.handle(make_message("entertainment-disabled", ConversationKey("personal", "p"), "舔狗日记"))

        self.assertEqual(result.route, "love_diary")
        self.assertEqual(result.replies, ("娱乐功能已关闭。",))
        self.assertEqual(diary.calls, 0)
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, "娱乐功能已关闭。")

    def test_group_activity_commands_bypass_mention_and_do_not_call_ai(self):
        features = RecordingHistoryFeatures(report="近7天龙王榜：\n1. 甲：9条")
        runtime, fake, sender = make_runtime(
            self, history_features=features, runtime_options={"history_enabled": True}
        )

        result = runtime.handle(make_message("stats-command", ConversationKey("group", "g"), "龙王统计"))

        self.assertEqual(result.route, "group_activity")
        self.assertEqual(result.replies, ("近7天龙王榜：\n1. 甲：9条",))
        self.assertEqual(features.activity_calls[0][1], {
            "descending": True,
            "exclude_message_id": "stats-command",
        })
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, result.replies[0])

    def test_personal_group_activity_command_is_rejected_without_cloud_query(self):
        features = RecordingHistoryFeatures()
        runtime, fake, _sender = make_runtime(
            self, history_features=features, runtime_options={"history_enabled": True}
        )

        result = runtime.handle(make_message("stats-personal", ConversationKey("personal", "p"), "潜水统计"))

        self.assertEqual(result.replies, ("龙王榜和潜水榜只支持群聊。",))
        self.assertEqual(features.activity_calls, [])
        self.assertEqual(fake.requests, [])

    def test_group_activity_cloud_failure_returns_fixed_message_without_ai(self):
        features = RecordingHistoryFeatures(error=RuntimeError("云端不可达"))
        runtime, fake, sender = make_runtime(
            self, history_features=features, runtime_options={"history_enabled": True}
        )

        result = runtime.handle(make_message("stats-failed", ConversationKey("group", "g"), "潜水统计"))

        self.assertEqual(result.replies, ("群聊发言统计服务暂时不可用，发送“菜单”查看所有功能。",))
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, result.replies[0])

    def test_anti_recall_can_be_disabled_and_never_calls_ai(self):
        features = RecordingHistoryFeatures()
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={"anti_recall_enabled": False},
        )

        result = runtime.handle(make_message(
            "recall-disabled", ConversationKey("group", "g"), "", message_type="50",
        ))

        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "anti_recall_disabled")
        self.assertEqual(features.recall_calls, [])
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_enabled_anti_recall_replies_in_same_allowlisted_conversation(self):
        recovered = RecallResult("u1", "张三", "source", 0, "云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        qinghua = FakeContentProvider("撤回后情话")
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            qinghua_provider=qinghua,
            runtime_options={"anti_recall_enabled": True},
        )
        key = ConversationKey("group", "g")

        result = runtime.handle(make_message("recall-enabled", key, "", sender="u1", message_type="50"))

        self.assertEqual(result.route, "anti_recall")
        self.assertEqual(result.replies, (
            "检测到 张三 撤回了一条消息，内容为：云端原文。撤回无效，已截图保存",
            "撤回后情话",
        ))
        self.assertEqual(features.recall_calls[0].message_id, "recall-enabled")
        self.assertEqual(fake.requests, [])
        self.assertEqual(qinghua.calls, 1)
        self.assertEqual([request.conversation for request in sender.requests], [key, key])
        self.assertNotEqual(sender.requests[0].delivery_id, sender.requests[1].delivery_id)
        self.assertEqual(
            [request.source_message_id for request in sender.requests],
            ["recall-enabled:reply:1", "recall-enabled:reply:2"],
        )

    def test_operator_recall_also_triggers_anti_recall_for_owner_testing(self):
        recovered = RecallResult("bot", "机器人本人", "source", 0, "本人撤回的云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        qinghua = FakeContentProvider("本人撤回后的情话")
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            qinghua_provider=qinghua,
            runtime_options={"anti_recall_enabled": True},
        )
        key = ConversationKey("personal", "p")

        result = runtime.handle(make_message(
            "operator-recall",
            key,
            "",
            sender="bot",
            origin="operator",
            message_type="50",
        ))

        self.assertEqual(result.route, "anti_recall")
        self.assertEqual(result.replies, (
            "检测到 机器人本人 撤回了一条消息，内容为：本人撤回的云端原文。撤回无效，已截图保存",
            "本人撤回后的情话",
        ))
        self.assertEqual(len(features.recall_calls), 1)
        self.assertEqual(fake.requests, [])
        self.assertEqual(qinghua.calls, 1)
        self.assertEqual([request.conversation for request in sender.requests], [key, key])

    def test_operator_group_recall_replies_in_same_allowlisted_group(self):
        recovered = RecallResult("bot", "机器人本人", "source", 0, "本人在群内撤回的云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        qinghua = FakeContentProvider("群内撤回后的情话")
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            qinghua_provider=qinghua,
            runtime_options={"anti_recall_enabled": True},
        )
        key = ConversationKey("group", "g")

        result = runtime.handle(make_message(
            "operator-group-recall",
            key,
            "",
            sender="bot",
            origin="operator",
            message_type="50",
        ))

        self.assertEqual(result.route, "anti_recall")
        self.assertEqual(len(features.recall_calls), 1)
        self.assertEqual(fake.requests, [])
        self.assertEqual(result.replies[-1], "群内撤回后的情话")
        self.assertEqual(qinghua.calls, 1)
        self.assertEqual([request.conversation for request in sender.requests], [key, key])

    def test_anti_recall_keeps_first_notice_when_qinghua_fails(self):
        recovered = RecallResult("u1", "张三", "source", 0, "云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        qinghua = FailingContentProvider("情话服务暂时不可用，发送“菜单”查看所有功能。")
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            qinghua_provider=qinghua,
            runtime_options={"anti_recall_enabled": True},
        )

        result = runtime.handle(make_message(
            "recall-qinghua-failed",
            ConversationKey("personal", "p"),
            "",
            sender="u1",
            message_type="50",
        ))

        self.assertEqual(result.status, "completed")
        self.assertEqual(result.replies, (
            "检测到 张三 撤回了一条消息，内容为：云端原文。撤回无效，已截图保存",
        ))
        self.assertEqual(qinghua.calls, 1)
        self.assertEqual(len(sender.requests), 1)
        self.assertEqual(fake.requests, [])

    def test_anti_recall_does_not_fetch_qinghua_when_first_notice_delivery_fails(self):
        recovered = RecallResult("u1", "张三", "source", 0, "云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        qinghua = FakeContentProvider("不应请求的情话")
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            qinghua_provider=qinghua,
            runtime_options={"anti_recall_enabled": True},
        )
        sender.callback = lambda request: DeliveryResult(
            "failed",
            request.delivery_id,
            error="发送失败",
        )

        result = runtime.handle(make_message(
            "recall-notice-failed",
            ConversationKey("personal", "p"),
            "",
            sender="u1",
            message_type="50",
        ))

        self.assertEqual(result.status, "delivery_failed")
        self.assertEqual(qinghua.calls, 0)
        self.assertEqual(len(sender.requests), 1)
        self.assertEqual(fake.requests, [])

    def test_automation_recall_echo_never_triggers_anti_recall(self):
        features = RecordingHistoryFeatures(recovered=RecallResult("bot", "机器人本人", "source", 0, "原文"))
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={"anti_recall_enabled": True},
        )

        result = runtime.handle(make_message(
            "automation-recall",
            ConversationKey("personal", "p"),
            "",
            sender="bot",
            origin="automation",
            message_type="50",
        ))

        self.assertEqual(result.reason, "automation_echo")
        self.assertEqual(features.recall_calls, [])
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_anti_recall_never_bypasses_allowlist(self):
        features = RecordingHistoryFeatures(recovered=RecallResult("u", "甲", "source", 0, "原文"))
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={"anti_recall_enabled": True},
        )

        result = runtime.handle(make_message(
            "recall-denied", ConversationKey("personal", "outside"), "", message_type="50",
        ))

        self.assertEqual(result.reason, "not_whitelisted")
        self.assertEqual(features.recall_calls, [])
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_anti_recall_without_cloud_source_stays_silent(self):
        features = RecordingHistoryFeatures(recovered=None)
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={"anti_recall_enabled": True},
        )

        result = runtime.handle(make_message(
            "recall-missing", ConversationKey("personal", "p"), "", message_type="50",
        ))

        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "recall_source_unavailable")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_runtime_projects_ai_lifecycle_from_one_event_stream(self):
        class EventSink:
            def __init__(self):
                self.events = []

            def publish(self, event):
                self.events.append(event)

        sink = EventSink()
        runtime, _fake, _sender = make_runtime(self, event_sink=sink)
        key = ConversationKey("personal", "p1")
        result = runtime.handle(make_message("events-1", key, "请回答"))
        self.assertEqual(result.status, "completed")
        kinds = [event.kind for event in sink.events]
        self.assertLess(kinds.index("processing_started"), kinds.index("model_wait_started"))
        self.assertLess(kinds.index("model_wait_started"), kinds.index("model_wait_finished"))
        self.assertLess(kinds.index("model_wait_finished"), kinds.index("reply_generated"))
        self.assertIn("reply_queued", kinds)
        turn_events = [event for event in sink.events if event.kind in {
            "processing_started", "model_wait_started", "model_wait_finished", "reply_queued", "reply_generated",
        }]
        self.assertEqual({event.turn_id for event in turn_events}, {turn_events[0].turn_id})
        self.assertTrue(turn_events[0].turn_id)

    def test_runtime_emits_message_completed_with_result_contract(self):
        class EventSink:
            def __init__(self):
                self.events = []

            def publish(self, event):
                self.events.append(event)

        sink = EventSink()
        runtime, _fake, _sender = make_runtime(self, event_sink=sink)
        key = ConversationKey("personal", "p1")
        message = make_message("completed-1", key, "普通消息", origin="operator")

        result = runtime.handle(message)

        completed = [item for item in sink.events if item.kind == "message_completed"]
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0].message_id, message.message_id)
        self.assertEqual(completed[0].state, result.status)
        self.assertEqual(completed[0].route, result.route)
        self.assertEqual(completed[0].data["status"], result.status)

    def test_personal_and_group_context_are_isolated(self):
        runtime, fake, _sender = make_runtime(self)
        personal = ConversationKey("personal", "p1")
        group = ConversationKey("group", "g1")
        self.assertEqual(runtime.handle(make_message("p-1", personal, "个人问题")).status, "completed")
        self.assertEqual(runtime.handle(make_message("g-1", group, "群问题", mentioned=True)).status, "completed")
        self.assertEqual(
            [request.messages[-1].content for request in fake.requests],
            ["个人问题", "群问题"],
        )

    def test_duplicate_message_is_processed_once_and_bot_message_ignored(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("personal", "p1")
        first = runtime.handle(make_message("same", key, "你好"))
        duplicate = runtime.handle(make_message("same", key, "你好"))
        bot = runtime.handle(make_message("bot-1", key, "回复", sender="bot", origin="automation"))
        self.assertEqual(first.status, "completed")
        self.assertEqual(duplicate.status, "duplicate")
        self.assertEqual(bot.status, "ignored")
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(len(sender.requests), 1)

    def test_keyword_has_priority_over_ai(self):
        runtime, fake, sender = make_runtime(self, keywords=(KeywordRule("ping", "pong", "exact"),))
        result = runtime.handle(make_message("m1", ConversationKey("personal", "p"), "ping"))
        self.assertEqual(result.route, "keyword")
        self.assertEqual(result.replies, ("pong",))
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, "pong")

    def test_ai_reply_prefix_is_applied_only_at_delivery(self):
        runtime, fake, sender = make_runtime(
            self,
            runtime_options={"ai_reply_prefix": "本条消息来自自动回复\n当前对话暂时在托管中。"},
        )
        key = ConversationKey("personal", "p")
        result = runtime.handle(make_message("prefixed-ai", key, "普通问题"))
        expected = "本条消息来自自动回复\n当前对话暂时在托管中。\nAI 回复"
        self.assertEqual(result.replies, (expected,))
        self.assertEqual(sender.requests[0].text, expected)
        self.assertEqual(fake.requests[0].messages[-1].content, "普通问题")

    def test_empty_ai_reply_prefix_preserves_existing_routes(self):
        runtime, fake, sender = make_runtime(
            self,
            runtime_options={"ai_reply_prefix": "   "},
            keywords=(KeywordRule("固定", "固定回复", "exact"),),
        )
        result = runtime.handle(make_message("unprefixed-keyword", ConversationKey("personal", "p"), "固定"))
        self.assertEqual(result.replies, ("固定回复",))
        self.assertEqual(sender.requests[0].text, "固定回复")
        self.assertEqual(fake.requests, [])

    def test_ai_reply_prefix_does_not_affect_summary_delivery(self):
        provider = FakeAIProvider("详细总结")
        runtime, _fake, sender = make_runtime(
            self,
            ai_provider=provider,
            runtime_options={"ai_reply_prefix": "本条消息来自自动回复", "history_enabled": True},
        )
        result = runtime.handle(make_message("prefixed-summary", ConversationKey("personal", "p"), "总结 3天"))
        self.assertEqual(result.replies, ("历史范围：无 至 无\n记录数：0 条\n以下是总结：\n详细总结",))
        self.assertEqual(sender.requests[0].text, result.replies[0])

    def test_ai_progress_and_real_skill_load_are_delivered_in_order_without_entering_context(self):
        provider = FakeAIProvider(responses=(
            ProviderResponse("", tool_calls=(ToolCall("skill", "skill_load", '{"name":"flight-manual"}'),)),
            ProviderResponse("已根据手册回答"),
        ))
        runtime, _fake, sender = make_runtime(
            self,
            ai_provider=provider,
            runtime_options={
                "ai_thinking_notice": "收到，正在思考。",
                "skill_loading_notice": "正在加载skill：{skill}",
                "skill_display_names": {"flight-manual": "《飞行技术管理手册》和《飞行人员训练大纲》"},
            },
        )

        result = runtime.handle(make_message("skill-progress", ConversationKey("personal", "p"), "飞行员如何转机型？"))

        self.assertEqual(result.replies, ("已根据手册回答",))
        self.assertEqual(
            [request.text for request in sender.requests],
            ["收到，正在思考。", "正在加载skill：《飞行技术管理手册》和《飞行人员训练大纲》", "已根据手册回答"],
        )
        transcript = provider.requests[-1].messages
        self.assertNotIn("收到，正在思考。", [message.content for message in transcript])
        self.assertNotIn("正在加载skill：《飞行技术管理手册》和《飞行人员训练大纲》", [message.content for message in transcript])

    def test_skill_loading_notice_never_exposes_an_unmapped_internal_name(self):
        provider = FakeAIProvider(responses=(
            ProviderResponse("", tool_calls=(ToolCall("skill", "skill_load", '{"name":"flight-manual"}'),)),
            ProviderResponse("最终回复"),
        ))
        runtime, _fake, sender = make_runtime(
            self,
            ai_provider=provider,
            runtime_options={"skill_loading_notice": "正在加载skill：{skill}"},
        )

        runtime.handle(make_message("unmapped-skill", ConversationKey("personal", "p"), "飞行员问题"))

        self.assertEqual([request.text for request in sender.requests], ["最终回复"])
        self.assertNotIn("flight-manual", "\n".join(request.text for request in sender.requests))

    def test_empty_progress_messages_disable_both_chat_notices(self):
        provider = FakeAIProvider(responses=(
            ProviderResponse("", tool_calls=(ToolCall("skill", "skill_load", '{"name":"flight-manual"}'),)),
            ProviderResponse("最终回复"),
        ))
        runtime, _fake, sender = make_runtime(
            self,
            ai_provider=provider,
            runtime_options={
                "ai_thinking_notice": "",
                "skill_loading_notice": "",
                "skill_display_names": {"flight-manual": "《飞行技术管理手册》和《飞行人员训练大纲》"},
            },
        )

        runtime.handle(make_message("disabled-progress", ConversationKey("personal", "p"), "飞行员问题"))

        self.assertEqual([request.text for request in sender.requests], ["最终回复"])

    def test_love_diary_keyword_uses_its_provider_before_ai(self):
        phrase = FakeContentProvider("来自服务的情话")
        runtime, fake, sender = make_runtime(self, entertainment=EntertainmentRegistry.default({"love_diary": phrase}))
        result = runtime.handle(make_message("love", ConversationKey("personal", "p"), "舔狗日记"))
        self.assertEqual(result.route, "love_diary")
        self.assertEqual(result.replies, ("来自服务的情话",))
        self.assertEqual(phrase.calls, 1)
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, "来自服务的情话")

    def test_policy_allowlist_and_group_mention(self):
        options = {"personal_allowlist": (AllowlistEntry("p"),), "group_allowlist": (AllowlistEntry("g"),)}
        runtime, fake, _sender = make_runtime(self, **options)
        group = ConversationKey("group", "g")
        self.assertEqual(runtime.handle(make_message("a", group, "问题", sender="u1")).status, "ignored")
        self.assertEqual(runtime.handle(make_message("b", ConversationKey("group", "other"), "问题", sender="u1", mentioned=True)).status, "ignored")
        self.assertEqual(runtime.handle(make_message("c", group, "问题", sender="u1", mentioned=True)).status, "completed")

    def test_allowlisted_group_custom_keyword_bypasses_mention(self):
        runtime, fake, sender = make_runtime(
            self,
            keywords=(KeywordRule("内部口令", "固定回复", "exact"),),
        )
        result = runtime.handle(make_message("keyword-group", ConversationKey("group", "g"), "内部口令"))
        self.assertEqual(result.route, "keyword")
        self.assertEqual(result.replies, ("固定回复",))
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, "固定回复")

    def test_allowlisted_remote_message_is_mirrored_to_bot_personal_conversation(self):
        key = ConversationKey("personal", "p")
        mirror = ConversationKey("personal", "bot")
        runtime, fake, sender = make_runtime(self, mirror_conversation=mirror)
        message = make_message("mirror-personal", key, "你今天有空吗？", sender="u1")
        result = runtime.handle(message)
        timestamp = message.sent_at.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(
            [(request.conversation, request.text) for request in sender.requests],
            [
                (mirror, f"EHOMEBOT 消息同步：u1于{timestamp}（北京时间）发来消息：你今天有空吗？"),
                (key, "AI 回复"),
            ],
        )

    def test_allowlisted_group_message_is_mirrored_without_triggering_ai_when_not_mentioned(self):
        key = ConversationKey("group", "g")
        mirror = ConversationKey("personal", "bot")
        runtime, fake, sender = make_runtime(self, mirror_conversation=mirror)
        result = runtime.handle(make_message("mirror-group", key, "群里通知", sender="u1"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "mention_required")
        self.assertEqual(fake.requests, [])
        self.assertEqual(len(sender.requests), 1)
        self.assertEqual(sender.requests[0].conversation, mirror)
        self.assertIn("群聊g中，u1于", sender.requests[0].text)
        self.assertIn("发来消息：群里通知", sender.requests[0].text)

    def test_allowlisted_group_mention_is_mirrored_and_replied_to_in_group(self):
        key = ConversationKey("group", "g")
        mirror = ConversationKey("personal", "bot")
        runtime, fake, sender = make_runtime(self, mirror_conversation=mirror, bot_name="EhomeBot")
        result = runtime.handle(make_message("mirror-group-mention", key, "@EhomeBot 请回复", sender="u1", mentioned=True))
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(fake.requests[0].messages[-1].content, "请回复")
        self.assertEqual([request.conversation for request in sender.requests], [mirror, key])
        self.assertIn("发来消息：@EhomeBot 请回复", sender.requests[0].text)
        self.assertEqual(sender.requests[1].text, "AI 回复")

    def test_unallowlisted_message_is_not_mirrored_and_duplicate_is_not_replayed(self):
        key = ConversationKey("personal", "not-whitelisted")
        mirror = ConversationKey("personal", "bot")
        runtime, fake, sender = make_runtime(self, mirror_conversation=mirror)
        first = runtime.handle(make_message("mirror-denied", key, "不会同步", sender="u1"))
        duplicate = runtime.handle(make_message("mirror-denied", key, "不会同步", sender="u1"))
        self.assertEqual(first.reason, "not_whitelisted")
        self.assertEqual(duplicate.status, "duplicate")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_bot_account_can_trigger_deterministic_commands_in_allowlisted_session(self):
        phrase = FakeContentProvider("自己触发的情话")
        runtime, fake, sender = make_runtime(self, entertainment=EntertainmentRegistry.default({"love_diary": phrase}))
        key = ConversationKey("personal", "p")
        result = runtime.handle(make_message("bot-command", key, "舔狗日记", sender="bot", origin="operator"))
        ignored = runtime.handle(make_message("bot-reply", key, "自己触发的情话", sender="bot", origin="automation"))
        self.assertEqual(result.route, "love_diary")
        self.assertEqual(ignored.status, "ignored")
        self.assertEqual(fake.requests, [])
        self.assertEqual([item.text for item in sender.requests], ["自己触发的情话"])

    def test_entertainment_keywords_use_independent_providers(self):
        countdown = FakeContentProvider("教师节 5天")
        kfc = FakeContentProvider("疯狂星期四文案")
        food = FakeContentProvider("今天吃水果")
        registry = EntertainmentRegistry.default({"countdown_day": countdown, "kfc_thursday": kfc, "food": food})
        runtime, fake, sender = make_runtime(self, entertainment=registry)
        countdown_result = runtime.handle(make_message("countdown", ConversationKey("personal", "p"), "倒数日"))
        kfc_result = runtime.handle(make_message("kfc", ConversationKey("personal", "p"), "疯狂星期四"))
        food_result = runtime.handle(make_message("food", ConversationKey("personal", "p"), "吃什么"))
        self.assertEqual(countdown_result.route, "countdown_day")
        self.assertEqual(kfc_result.route, "kfc_thursday")
        self.assertEqual(food_result.route, "food")
        self.assertEqual([countdown.calls, kfc.calls, food.calls], [1, 1, 1])
        self.assertEqual([item.text for item in sender.requests], ["教师节 5天", "疯狂星期四文案", "今天吃水果"])
        self.assertEqual(fake.requests, [])

    def test_entertainment_aliases_share_their_feature_provider(self):
        love_diary = FakeContentProvider("舔狗日记内容")
        kfc = FakeContentProvider("疯狂星期四文案")
        food = FakeContentProvider("今天吃水果")
        registry = EntertainmentRegistry.default({"love_diary": love_diary, "kfc_thursday": kfc, "food": food})
        runtime, fake, sender = make_runtime(self, entertainment=registry)
        cases = (
            ("舔狗日记", "love_diary"),
            ("舔狗", "love_diary"),
            ("舔我", "love_diary"),
            ("疯狂星期四", "kfc_thursday"),
            ("疯狂星期4", "kfc_thursday"),
            ("肯德基", "kfc_thursday"),
            ("KFC", "kfc_thursday"),
            ("吃什么", "food"),
        )
        for index, (keyword, route) in enumerate(cases):
            with self.subTest(keyword=keyword):
                result = runtime.handle(
                    make_message(f"entertainment-{index}", ConversationKey("personal", "p"), keyword)
                )
                self.assertEqual(result.route, route)

        self.assertEqual((love_diary.calls, kfc.calls, food.calls), (3, 4, 1))
        self.assertEqual(len(sender.requests), len(cases))
        self.assertEqual(fake.requests, [])

    def test_entertainment_service_failure_returns_a_friendly_reply_without_ai(self):
        countdown = FailingContentProvider("倒数日服务暂时不可用，请稍后再试。")
        registry = EntertainmentRegistry.default({"countdown_day": countdown})
        runtime, fake, sender = make_runtime(self, entertainment=registry)
        result = runtime.handle(make_message("countdown-failed", ConversationKey("personal", "p"), "倒数日"))
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.route, "countdown_day")
        self.assertEqual(result.replies, ("倒数日服务暂时不可用，发送“菜单”查看所有功能。",))
        self.assertEqual(countdown.calls, 1)
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, result.replies[0])

    def test_entertainment_keywords_require_an_exact_match(self):
        countdown = FakeContentProvider("教师节 5天")
        registry = EntertainmentRegistry.default({"countdown_day": countdown})
        runtime, fake, _sender = make_runtime(self, entertainment=registry)
        result = runtime.handle(make_message("countdown-question", ConversationKey("personal", "p"), "请告诉我倒数日"))
        self.assertEqual(result.route, "ai")
        self.assertEqual(countdown.calls, 0)
        self.assertEqual(len(fake.requests), 1)

    def test_parameterized_entertainment_commands_use_the_registered_provider(self):
        hot = ParameterizedContentProvider("热榜结果")
        fortune = ParameterizedContentProvider("运势结果")
        registry = EntertainmentRegistry.default({"daily_hot": hot, "fortune": fortune})
        runtime, fake, sender = make_runtime(self, entertainment=registry)
        key = ConversationKey("personal", "p")

        hot_result = runtime.handle(make_message("hot", key, "热榜 微博"))
        fortune_result = runtime.handle(make_message("fortune", key, "运势 白羊"))

        self.assertEqual(hot_result.route, "daily_hot")
        self.assertEqual(fortune_result.route, "fortune")
        self.assertEqual((hot.arguments, fortune.arguments), (["微博"], ["白羊"]))
        self.assertEqual([item.text for item in sender.requests], ["热榜结果：微博", "运势结果：白羊"])
        self.assertEqual(fake.requests, [])

    def test_bot_account_command_cannot_bypass_session_allowlist(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("personal", "not-whitelisted")
        result = runtime.handle(make_message("bot-command-outside", key, "菜单", sender="bot", origin="operator"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "not_whitelisted")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_attachments_and_unknown_attachment_errors_are_explicit(self):
        runtime, fake, _sender = make_runtime(self)
        key = ConversationKey("personal", "p")
        image = make_message("image", key, "看图", attachments=(Attachment("image", uri="data:image/png;base64,AA"),))
        self.assertEqual(runtime.handle(image).status, "completed")
        file_message = make_message("file", key, "看文件", attachments=(Attachment("file", name="说明.txt", uri="memory://file"),))
        self.assertEqual(runtime.handle(file_message).status, "completed")
        unsupported = make_message("archive", key, "文件", attachments=(Attachment("unknown", name="x.bin"),))
        failed = runtime.handle(unsupported)
        self.assertEqual(failed.status, "failed")
        self.assertIn("不支持", failed.error)

    def test_operator_plain_text_is_observed_without_triggering_ai(self):
        runtime, fake, sender = make_runtime(self)
        result = runtime.handle(make_message("operator-plain", ConversationKey("personal", "p"), "普通聊天", origin="operator"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "operator_non_command")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_summary_command_requires_argument_space(self):
        history = RecordingHistoryProvider()
        provider = FakeAIProvider("三天总结")
        runtime, _fake, _sender = make_runtime(
            self, ai_provider=provider, history=history, runtime_options={"history_enabled": True}
        )
        result = runtime.handle(make_message("summary", ConversationKey("personal", "p"), "总结 3天"))
        self.assertEqual(result.route, "summary")
        self.assertEqual(result.replies, ("历史范围：无 至 无\n记录数：0 条\n以下是总结：\n三天总结",))
        self.assertIn("历史记录（JSON）：[]", provider.requests[0].messages[-1].content)
        self.assertEqual(provider.requests[0].tool_choice, "auto")
        self.assertEqual(len(provider.requests), 1)
        self.assertEqual(provider.requests[0].tools, ())
        self.assertEqual(provider.requests[0].system_layers.skill_index, ())
        self.assertEqual(history.calls[0][1]["limit"], 100)
        self.assertEqual(history.calls[0][1]["start"] is not None, True)
        self.assertTrue(any("历史总结专用回合" in item.content for item in provider.requests[0].system_layers.runtime_facts))

    def test_oversized_history_sends_each_independent_summary_as_soon_as_it_returns(self):
        class EventSink:
            def __init__(self):
                self.events = []

            def publish(self, event):
                self.events.append(event)

        sink = EventSink()
        history = PagedHistoryProvider(tuple(_history_record(index, f"记录 {index}：" + "甲" * 1000) for index in range(4)))
        provider = FakeAIProvider(responses=(ProviderResponse("第一段总结"), ProviderResponse("第二段总结")))
        runtime, _fake, sender = make_runtime(
            self,
            ai_provider=provider,
            history=history,
            event_sink=sink,
            runtime_options={"context_limit": 3200, "history_enabled": True},
        )

        result = runtime.handle(make_message("summary-stream", ConversationKey("personal", "p"), "总结 全部"))

        self.assertEqual(len(provider.requests), 2)
        self.assertEqual(len(sender.requests), 2)
        self.assertEqual(len(result.replies), 2)
        self.assertIn("历史范围：2026-09-01 08:00:00 至 2026-09-01 08:03:00", result.replies[0])
        self.assertIn("第 1 段：2026-09-01 08:00:00 至 2026-09-01 08:01:00，2 条", result.replies[0])
        self.assertIn("第一段总结", result.replies[0])
        self.assertIn("第 2 段：2026-09-01 08:02:00 至 2026-09-01 08:03:00，2 条", result.replies[1])
        self.assertIn("第二段总结", result.replies[1])
        self.assertNotIn("已有摘要", provider.requests[1].messages[-1].content)
        self.assertNotIn("history-0", provider.requests[1].messages[-1].content)
        kinds = [event.kind for event in sink.events]
        first_finished = next(index for index, event in enumerate(sink.events) if event.kind == "model_wait_finished" and event.turn_id.endswith("history-1"))
        first_reply = kinds.index("reply_generated")
        second_started = next(index for index, event in enumerate(sink.events) if event.kind == "model_wait_started" and event.turn_id.endswith("history-2"))
        self.assertLess(first_finished, first_reply)
        self.assertLess(first_reply, second_started)

    def test_summary_does_not_call_the_model_when_history_evidence_fails(self):
        history = RecordingHistoryProvider(error=RuntimeError("云端不可达"))
        runtime, provider, sender = make_runtime(
            self, history=history, runtime_options={"history_enabled": True}
        )
        result = runtime.handle(make_message("summary-error", ConversationKey("personal", "p"), "总结 全部"))
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.route, "summary")
        self.assertEqual(result.replies, ("历史查询服务暂时不可用，发送“菜单”查看所有功能。",))
        self.assertEqual(len(history.calls), 1)
        self.assertEqual(provider.requests, [])
        self.assertEqual(sender.requests[0].text, "历史查询服务暂时不可用，发送“菜单”查看所有功能。")

    def test_fixed_commands_use_exact_chinese_words(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("personal", "p")
        help_result = runtime.handle(make_message("help", key, "菜单", origin="operator"))
        status_result = runtime.handle(make_message("status", key, "状态", origin="operator"))
        clear_result = runtime.handle(make_message("clear", key, "清空", origin="operator"))
        self.assertEqual((help_result.route, status_result.route, clear_result.route), ("command", "command", "command"))
        self.assertEqual(help_result.replies, (
            "欢迎使用EHOMEBOT！查看BOT所有功能：菜单\n\n"
            "万能查询：\n"
            "查 飞行经历 姓名 YYYY/MM/DD-YYYY/MM/DD\n"
            "查 背景 姓名\n"
            "查 技术等级 姓名\n"
            "查 运行资格 姓名\n"
            "查 资质 资格代码（如 RAMA）\n"
            "查 资质 CAP（全部机长/教员名单）\n"
            "查 资质 FO（全部副驾驶名单）\n"
            "查 资质 A+B-C（+并集，-差集，结果去重）\n"
            "查 CAAC 注册人员\n"
            "查 CAAC 语言 姓名（执照备注）\n"
            "查 CAAC 机长航线 姓名\n"
            "锁班（查看可用类型）\n"
            "锁班 姓名 锁班类型 YYYY/MM/DD-YYYY/MM/DD [备注内容]\n\n"
            "AI功能：\n"
            "查看运行状态：状态；停止当前回复：停止；清空上下文：清空\n\n"
            "历史功能：\n"
            "总结 X天；总结 全部；龙王统计；潜水统计\n\n"
            "娱乐功能：\n"
            "关键词：舔狗日记、舔狗、舔我；倒数日；疯狂星期四、疯狂星期4、肯德基、KFC、kfc；吃什么；今日新闻；历史上的今天；热榜；热榜 平台名；运势；运势 星座；",
        ))
        self.assertIn("模型服务：可用", status_result.replies[0])
        self.assertNotIn("当前模型", status_result.replies[0])
        self.assertNotIn("fake", status_result.replies[0])
        self.assertEqual(clear_result.replies, ("已清空当前会话上下文。",))
        self.assertEqual(fake.requests, [])
        self.assertEqual(len(sender.requests), 3)

    def test_retired_slash_commands_and_invalid_summary_syntax_are_rejected(self):
        runtime, fake, sender = make_runtime(self, keywords=(KeywordRule("/help", "旧关键词旁路", "exact"),))
        key = ConversationKey("personal", "p")
        values = (
            "/help", "/status", "/stop", "/clear",
            "/ help", "/ status", "/ stop", "/ clear",
            "/总结 3天", "总结3天", "定时任务 明天提醒我", "/\thelp",
        )
        for index, text in enumerate(values):
            origin = "remote" if index == 0 else "operator"
            result = runtime.handle(make_message(f"legacy-{index}", key, text, origin=origin))
            self.assertEqual(result.status, "ignored")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_retired_schedule_command_is_ordinary_operator_message(self):
        runtime, fake, sender = make_runtime(self)
        result = runtime.handle(make_message("work-empty", ConversationKey("personal", "p"), "定时任务", origin="operator"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "operator_non_command")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_stop_cancels_active_turn_and_discards_late_ai_result(self):
        class BlockingProvider:
            name = "blocking"

            def __init__(self):
                self.requests = []
                self.started = threading.Event()
                self.release = threading.Event()

            def complete(self, request, *, timeout=None):
                self.requests.append(request)
                self.started.set()
                self.release.wait(2)
                return ProviderResponse("迟到回复", "fake", self.name)

            def health_check(self, *, timeout=None):
                return None

        provider = BlockingProvider()
        runtime, _fake, sender = make_runtime(self, ai_provider=provider)
        key = ConversationKey("personal", "p")
        settled = {}

        worker = threading.Thread(target=lambda: settled.setdefault("reply", runtime.handle(make_message("slow", key, "慢问题"))))
        worker.start()
        self.assertTrue(provider.started.wait(1))
        stop = runtime.handle(make_message("stop", key, "停止", origin="operator"))
        provider.release.set()
        worker.join(2)

        self.assertFalse(worker.is_alive())
        self.assertEqual(stop.replies, ("已停止当前会话的回复生成。",))
        self.assertEqual(settled["reply"].status, "cancelled")
        self.assertNotIn("迟到回复", [request.text for request in sender.requests])

    def test_stop_without_active_turn_reports_current_state(self):
        runtime, fake, sender = make_runtime(self)
        result = runtime.handle(make_message("stop-idle", ConversationKey("personal", "p"), "停止", origin="operator"))
        self.assertEqual(result.replies, ("当前会话没有正在生成的回复。",))
        self.assertEqual(fake.requests, [])
        self.assertEqual(len(sender.requests), 1)

    def test_different_conversations_generate_in_parallel(self):
        class ParallelProvider:
            name = "parallel"

            def __init__(self):
                self.requests = []
                self.barrier = threading.Barrier(2)

            def complete(self, request, *, timeout=None):
                self.requests.append(request)
                self.barrier.wait(2)
                user_text = request.messages[-1].content
                return ProviderResponse(f"回复-{user_text}", "fake", self.name)

            def health_check(self, *, timeout=None):
                return None

        provider = ParallelProvider()
        runtime, _fake, sender = make_runtime(self, ai_provider=provider)
        first = ConversationKey("personal", "p")
        second = ConversationKey("personal", "p1")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = tuple(pool.map(runtime.handle, (make_message("one", first, "一"), make_message("two", second, "二"))))
        self.assertEqual({result.replies[0] for result in results}, {"回复-一", "回复-二"})
        self.assertEqual({request.conversation for request in sender.requests}, {first, second})

    def test_ai_switch_can_disable_remote_reply(self):
        runtime, fake, sender = make_runtime(self, ai_enabled=False)
        result = runtime.handle(make_message("disabled", ConversationKey("personal", "p"), "问题"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "ai_disabled")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_ai_switch_does_not_disable_fixed_commands_or_independent_features(self):
        diary = FakeContentProvider("独立娱乐结果")
        registry = EntertainmentRegistry.default({"love_diary": diary})

        class QueryClient:
            def __init__(self):
                self.sessions = []
                self.calls = []

            def require_session(self, system_id):
                self.sessions.append(system_id)

            def execute(self, operation, parameters):
                self.calls.append((operation, dict(parameters)))
                return UniversalQueryResult(
                    operation,
                    {"ok": True, "state": "completed", "operation": operation,
                     "result": {"summary": {"total": 3}, "tables": []}},
                )

        client = QueryClient()
        runtime, fake, sender = make_runtime(
            self,
            ai_enabled=False,
            entertainment=registry,
            universal_query_client=client,
        )
        key = ConversationKey("personal", "p")
        menu = runtime.handle(make_message("ai-off-menu", key, "菜单"))
        status = runtime.handle(make_message("ai-off-status", key, "状态"))
        query = runtime.handle(make_message("ai-off-query", key, "查 CAAC 注册人员"))
        entertainment = runtime.handle(make_message("ai-off-entertainment", key, "舔狗日记"))

        self.assertEqual(menu.status, "completed")
        self.assertIn("万能查询：", menu.replies[0])
        self.assertEqual(status.replies[0].splitlines()[2], "AI功能：已关闭")
        self.assertEqual(query.replies, ("3",))
        self.assertEqual(entertainment.replies, ("独立娱乐结果",))
        self.assertEqual(client.sessions, ["caac-fsop"])
        self.assertEqual(diary.calls, 1)
        self.assertEqual(fake.requests, [])

if __name__ == "__main__":
    unittest.main()
