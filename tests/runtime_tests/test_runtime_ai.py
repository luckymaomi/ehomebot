import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from tests.support.runtime_fakes import (
    Attachment,
    ConversationKey,
    FakeAIProvider,
    KeywordRule,
    ProviderResponse,
    ToolCall,
    make_message,
    make_runtime,
)
from core.errors import AIError
class RuntimeAiTests(unittest.TestCase):
    def test_model_failures_are_projected_without_provider_details(self):
        class EventSink:
            def __init__(self):
                self.events = []

            def publish(self, event):
                self.events.append(event)

        provider = FakeAIProvider(fail=AIError("provider_request_too_large", "Provider xfai HTTP 414"))
        sink = EventSink()
        runtime, _fake, sender = make_runtime(self, ai_provider=provider, event_sink=sink)

        result = runtime.handle(make_message("oversized", ConversationKey("personal", "p"), "问 内容"))

        self.assertEqual(result.replies, ("AI服务暂时不可用，发送“菜单”查看所有功能。",))
        self.assertEqual([item.text for item in sender.requests], list(result.replies))
        failures = [event.detail for event in sink.events if event.kind in {"model_wait_finished", "processing_failed"}]
        self.assertEqual(failures, ["当前上下文过长，AI服务暂时不可用", "当前上下文过长，AI服务暂时不可用"])
        self.assertNotIn("Provider", "\n".join(failures))

    def test_runtime_projects_ai_lifecycle_from_one_event_stream(self):
        class EventSink:
            def __init__(self):
                self.events = []

            def publish(self, event):
                self.events.append(event)

        sink = EventSink()
        runtime, _fake, _sender = make_runtime(self, event_sink=sink)
        key = ConversationKey("personal", "p1")
        result = runtime.handle(make_message("events-1", key, "问 请回答"))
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
        self.assertEqual(runtime.handle(make_message("p-1", personal, "问 个人问题")).status, "completed")
        self.assertEqual(runtime.handle(make_message("g-1", group, "群问题", mentioned=True)).status, "completed")
        self.assertEqual(
            [request.messages[-1].content for request in fake.requests],
            ["个人问题", "群问题"],
        )

    def test_duplicate_message_is_processed_once_and_bot_message_ignored(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("personal", "p1")
        first = runtime.handle(make_message("same", key, "问 你好"))
        duplicate = runtime.handle(make_message("same", key, "问 你好"))
        bot = runtime.handle(make_message("bot-1", key, "回复", sender="bot", origin="automation"))
        self.assertEqual(first.status, "completed")
        self.assertEqual(duplicate.status, "duplicate")
        self.assertEqual(bot.status, "ignored")
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(len(sender.requests), 1)

    def test_ai_reply_prefix_is_applied_only_at_delivery(self):
        runtime, fake, sender = make_runtime(
            self,
            runtime_options={"ai_reply_prefix": "本条消息来自自动回复\n当前对话暂时在托管中。"},
        )
        key = ConversationKey("personal", "p")
        result = runtime.handle(make_message("prefixed-ai", key, "问 普通问题"))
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

        result = runtime.handle(make_message("skill-progress", ConversationKey("personal", "p"), "问 飞行员如何转机型？"))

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

        runtime.handle(make_message("unmapped-skill", ConversationKey("personal", "p"), "问 飞行员问题"))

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

        runtime.handle(make_message("disabled-progress", ConversationKey("personal", "p"), "问 飞行员问题"))

        self.assertEqual([request.text for request in sender.requests], ["最终回复"])

    def test_attachments_and_unknown_attachment_errors_are_explicit(self):
        runtime, fake, _sender = make_runtime(self)
        key = ConversationKey("personal", "p")
        image = make_message("image", key, "问 看图", attachments=(Attachment("image", uri="data:image/png;base64,AA"),))
        self.assertEqual(runtime.handle(image).status, "completed")
        file_message = make_message("file", key, "问 看文件", attachments=(Attachment("file", name="说明.txt", uri="memory://file"),))
        self.assertEqual(runtime.handle(file_message).status, "completed")
        unsupported = make_message("archive", key, "问 文件", attachments=(Attachment("unknown", name="x.bin"),))
        failed = runtime.handle(unsupported)
        self.assertEqual(failed.status, "failed")
        self.assertIn("不支持", failed.error)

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

        worker = threading.Thread(target=lambda: settled.setdefault("reply", runtime.handle(make_message("slow", key, "问 慢问题"))))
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
            results = tuple(pool.map(runtime.handle, (make_message("one", first, "问 一"), make_message("two", second, "问 二"))))
        self.assertEqual({result.replies[0] for result in results}, {"回复-一", "回复-二"})
        self.assertEqual({request.conversation for request in sender.requests}, {first, second})

    def test_ai_switch_can_disable_remote_reply(self):
        runtime, fake, sender = make_runtime(self, ai_enabled=False)
        result = runtime.handle(make_message("disabled", ConversationKey("personal", "p"), "问 问题"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "ai_disabled")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])
