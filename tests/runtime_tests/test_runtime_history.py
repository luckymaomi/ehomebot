import unittest

from tests.support.runtime_fakes import (
    ConversationKey,
    FakeAIProvider,
    PagedHistoryProvider,
    ProviderResponse,
    RecordingHistoryFeatures,
    RecordingHistoryProvider,
    _history_record,
    make_message,
    make_runtime,
)
class RuntimeHistoryTests(unittest.TestCase):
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
