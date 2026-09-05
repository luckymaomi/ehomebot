import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from channels.fake import CallbackOutboundSender
from core.contracts import AIResponse, Attachment, ConversationKey, ToolCall
from features.content import ContentProviderError
from features.registry import EntertainmentRegistry
from policy.config import AllowlistEntry, KeywordRule
from scheduler.service import Scheduler
from tests.support.runtime_factory import make_message, make_runtime
from ai.providers.fake import FakeAIProvider


class FakeContentProvider:
    def __init__(self, value: str):
        self.value, self.calls = value, 0

    def fetch(self) -> str:
        self.calls += 1
        return self.value


class FailingContentProvider:
    def __init__(self, message: str):
        self.message, self.calls = message, 0

    def fetch(self) -> str:
        self.calls += 1
        raise ContentProviderError(self.message)


class RuntimeTests(unittest.TestCase):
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

    def test_personal_and_group_context_are_isolated(self):
        runtime, fake, _sender = make_runtime(self)
        personal = ConversationKey("personal", "p1")
        group = ConversationKey("group", "g1")
        self.assertEqual(runtime.handle(make_message("p-1", personal, "个人问题")).status, "completed")
        self.assertEqual(runtime.handle(make_message("g-1", group, "群问题", mentioned=True)).status, "completed")
        self.assertEqual([request.conversation for request in fake.requests], [personal, group])
        self.assertNotEqual(fake.requests[0].conversation, fake.requests[1].conversation)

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
        self.assertEqual(result.reply, "pong")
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
        self.assertEqual(result.reply, expected)
        self.assertEqual(sender.requests[0].text, expected)
        self.assertEqual(fake.requests[0].input_message.text, "普通问题")

    def test_empty_ai_reply_prefix_preserves_existing_routes(self):
        runtime, fake, sender = make_runtime(
            self,
            runtime_options={"ai_reply_prefix": "   "},
            keywords=(KeywordRule("固定", "固定回复", "exact"),),
        )
        result = runtime.handle(make_message("unprefixed-keyword", ConversationKey("personal", "p"), "固定"))
        self.assertEqual(result.reply, "固定回复")
        self.assertEqual(sender.requests[0].text, "固定回复")
        self.assertEqual(fake.requests, [])

    def test_ai_reply_prefix_does_not_affect_summary_delivery(self):
        provider = FakeAIProvider(responses=(
            AIResponse("", "fake", "fake", tool_calls=(ToolCall("history", "history_query", '{"days":3}'),)),
            AIResponse("详细总结", "fake", "fake"),
        ))
        runtime, _fake, sender = make_runtime(
            self,
            ai_provider=provider,
            runtime_options={"ai_reply_prefix": "本条消息来自自动回复"},
        )
        result = runtime.handle(make_message("prefixed-summary", ConversationKey("personal", "p"), "总结 3天"))
        self.assertEqual(result.reply, "详细总结")
        self.assertEqual(sender.requests[0].text, "详细总结")

    def test_love_diary_keyword_uses_its_provider_before_ai(self):
        phrase = FakeContentProvider("来自服务的情话")
        runtime, fake, sender = make_runtime(self, entertainment=EntertainmentRegistry.default({"love_diary": phrase}))
        result = runtime.handle(make_message("love", ConversationKey("personal", "p"), "舔狗日记"))
        self.assertEqual(result.route, "love_diary")
        self.assertEqual(result.reply, "来自服务的情话")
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
        self.assertEqual(len(fake.requests), 1)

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
        self.assertEqual(fake.requests[0].input_message.text, "请回复")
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
        registry = EntertainmentRegistry.default({"countdown_day": countdown, "kfc_thursday": kfc})
        runtime, fake, sender = make_runtime(self, entertainment=registry)
        countdown_result = runtime.handle(make_message("countdown", ConversationKey("personal", "p"), "倒数日"))
        kfc_result = runtime.handle(make_message("kfc", ConversationKey("personal", "p"), "疯狂星期四"))
        self.assertEqual(countdown_result.route, "countdown_day")
        self.assertEqual(kfc_result.route, "kfc_thursday")
        self.assertEqual([countdown.calls, kfc.calls], [1, 1])
        self.assertEqual([item.text for item in sender.requests], ["教师节 5天", "疯狂星期四文案"])
        self.assertEqual(fake.requests, [])

    def test_entertainment_aliases_share_their_feature_provider(self):
        love_diary = FakeContentProvider("舔狗日记内容")
        kfc = FakeContentProvider("疯狂星期四文案")
        registry = EntertainmentRegistry.default({"love_diary": love_diary, "kfc_thursday": kfc})
        runtime, fake, sender = make_runtime(self, entertainment=registry)
        cases = (
            ("舔狗日记", "love_diary"),
            ("舔狗", "love_diary"),
            ("舔我", "love_diary"),
            ("疯狂星期四", "kfc_thursday"),
            ("疯狂星期4", "kfc_thursday"),
            ("肯德基", "kfc_thursday"),
            ("KFC", "kfc_thursday"),
        )
        for index, (keyword, route) in enumerate(cases):
            with self.subTest(keyword=keyword):
                result = runtime.handle(
                    make_message(f"entertainment-{index}", ConversationKey("personal", "p"), keyword)
                )
                self.assertEqual(result.route, route)

        self.assertEqual((love_diary.calls, kfc.calls), (3, 4))
        self.assertEqual(len(sender.requests), len(cases))
        self.assertEqual(fake.requests, [])

    def test_entertainment_service_failure_returns_a_friendly_reply_without_ai(self):
        countdown = FailingContentProvider("倒数日服务暂时不可用，请稍后再试。")
        registry = EntertainmentRegistry.default({"countdown_day": countdown})
        runtime, fake, sender = make_runtime(self, entertainment=registry)
        result = runtime.handle(make_message("countdown-failed", ConversationKey("personal", "p"), "倒数日"))
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.route, "countdown_day")
        self.assertEqual(result.reply, "倒数日服务暂时不可用，请稍后再试。")
        self.assertEqual(countdown.calls, 1)
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, result.reply)

    def test_entertainment_keywords_require_an_exact_match(self):
        countdown = FakeContentProvider("教师节 5天")
        registry = EntertainmentRegistry.default({"countdown_day": countdown})
        runtime, fake, _sender = make_runtime(self, entertainment=registry)
        result = runtime.handle(make_message("countdown-question", ConversationKey("personal", "p"), "请告诉我倒数日"))
        self.assertEqual(result.route, "ai")
        self.assertEqual(countdown.calls, 0)
        self.assertEqual(len(fake.requests), 1)

    def test_bot_account_command_cannot_bypass_session_allowlist(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("personal", "not-whitelisted")
        result = runtime.handle(make_message("bot-command-outside", key, "/help", sender="bot", origin="operator"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "not_whitelisted")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_multimodel_switch_changes_provider_only(self):
        runtime, fake, _sender = make_runtime(self)
        second = FakeAIProvider("第二模型")
        runtime.ai.register("second", second)
        runtime.ai.switch("second")
        result = runtime.handle(make_message("m", ConversationKey("personal", "p"), "问题"))
        self.assertEqual(result.reply, "第二模型")
        self.assertEqual(second.requests[0].conversation, ConversationKey("personal", "p"))
        self.assertEqual(fake.requests, [])

    def test_attachments_and_unknown_attachment_errors_are_explicit(self):
        runtime, fake, _sender = make_runtime(self)
        key = ConversationKey("personal", "p")
        image = make_message("image", key, "看图", attachments=(Attachment("image", uri="data:image/png;base64,AA"),))
        self.assertEqual(runtime.handle(image).status, "completed")
        self.assertEqual(fake.requests[0].attachments[0].kind, "image")
        file_message = make_message("file", key, "看文件", attachments=(Attachment("file", name="说明.txt", uri="memory://file"),))
        self.assertEqual(runtime.handle(file_message).status, "completed")
        self.assertEqual(fake.requests[1].attachments[0].kind, "file")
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
        provider = FakeAIProvider(responses=(
            AIResponse("", "fake", "fake", tool_calls=(ToolCall("history", "history_query", '{"days":3}'),)),
            AIResponse("三天总结", "fake", "fake"),
        ))
        runtime, _fake, _sender = make_runtime(self, ai_provider=provider)
        result = runtime.handle(make_message("summary", ConversationKey("personal", "p"), "总结 3天"))
        self.assertEqual(result.route, "summary")
        self.assertEqual(result.reply, "三天总结")
        self.assertEqual(provider.requests[0].purpose, "summary")

    def test_fixed_commands_follow_slash_without_a_space(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("personal", "p")
        help_result = runtime.handle(make_message("help", key, "/help", origin="operator"))
        status_result = runtime.handle(make_message("status", key, "/status", origin="operator"))
        clear_result = runtime.handle(make_message("clear", key, "/clear", origin="operator"))
        self.assertEqual((help_result.route, status_result.route, clear_result.route), ("command", "command", "command"))
        self.assertIn("欢迎使用EHOMEBOT", help_result.reply)
        self.assertIn("查看菜单：/help", help_result.reply)
        self.assertIn("总结 X天", help_result.reply)
        self.assertIn("创建任务：定时任务 <自然语言>", help_result.reply)
        self.assertIn("查看任务：定时任务 查看我的任务", help_result.reply)
        self.assertIn("取消任务：定时任务 取消任务 <任务ID>", help_result.reply)
        self.assertIn("关键词：舔狗日记、舔狗、舔我\n关键词：倒数日\n关键词：疯狂星期四、疯狂星期4、肯德基、KFC、kfc", help_result.reply)
        self.assertIn("当前会话日程", status_result.reply)
        self.assertIn("模型服务：可用", status_result.reply)
        self.assertNotIn("当前模型", status_result.reply)
        self.assertNotIn("fake", status_result.reply)
        self.assertEqual(clear_result.reply, "已清空当前会话上下文。")
        self.assertEqual(fake.requests, [])
        self.assertEqual(len(sender.requests), 3)

    def test_legacy_command_and_compact_summary_syntax_are_rejected(self):
        runtime, fake, sender = make_runtime(self, keywords=(KeywordRule("/ help", "旧关键词旁路", "exact"),))
        key = ConversationKey("personal", "p")
        values = ("/ help", "/ status", "/ stop", "/ clear", "/总结 3天", "总结3天", "/work 明天提醒我", "/\thelp")
        for index, text in enumerate(values):
            origin = "remote" if index == 0 else "operator"
            result = runtime.handle(make_message(f"legacy-{index}", key, text, origin=origin))
            self.assertEqual(result.status, "ignored")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_schedule_command_requires_natural_language_after_a_space(self):
        runtime, fake, sender = make_runtime(self)
        result = runtime.handle(make_message("work-empty", ConversationKey("personal", "p"), "定时任务", origin="operator"))
        self.assertEqual(result.route, "command")
        self.assertIn("定时任务 <自然语言>", result.reply)
        self.assertEqual(fake.requests, [])
        self.assertEqual(len(sender.requests), 1)

    def test_schedule_command_calls_schedule_tool_and_persists_current_conversation(self):
        key = ConversationKey("personal", "p")
        provider = FakeAIProvider(responses=(
            AIResponse(
                "",
                "fake",
                "fake",
                tool_calls=(ToolCall(
                    "schedule-call",
                    "schedule_create",
                    '{"name":"提交报告","reminder_text":"记得提交报告","schedule_type":"once","run_at":"2099-01-01T17:00:00+08:00"}',
                ),),
            ),
            AIResponse("已创建提交报告提醒。", "fake", "fake"),
        ))
        runtime, _fake, sender = make_runtime(self, ai_provider=provider, bot_name="张峻哲")
        result = runtime.handle(make_message("work", key, "定时任务 今天下午五点提醒我提交报告", sender="刘玉琨", origin="operator"))
        self.assertEqual(result.route, "work")
        self.assertEqual(result.reply, "已创建提交报告提醒。")
        self.assertEqual(provider.requests[0].purpose, "work")
        self.assertEqual([item["function"]["name"] for item in provider.requests[0].tools], [
            "schedule_create", "schedule_list", "schedule_delete",
        ])
        tasks = runtime.scheduler.list(key)
        self.assertEqual((tasks[0].name, tasks[0].reminder_text), ("提交报告", "记得提交报告"))
        self.assertEqual(tasks[0].owner_name, "张峻哲")
        self.assertEqual(sender.requests[0].text, "已创建提交报告提醒。")
        listed = runtime.handle(make_message("work-list-after-create", key, "定时任务 查看我的任务", sender="刘玉琨", origin="operator"))
        self.assertIn("张峻哲，您当前有1个任务：", listed.reply)

    def test_schedule_list_is_a_deterministic_plain_text_reply(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("personal", "p")
        now = datetime(2026, 9, 5, 11, 0, tzinfo=timezone.utc)
        runtime.scheduler.create(
            key,
            name="起来动一下",
            reminder_text="现在是时候起来动一下了！",
            schedule_type="once",
            run_at=datetime(2026, 9, 5, 11, 3, 32, tzinfo=timezone.utc),
            now=now,
        )
        result = runtime.handle(make_message("schedule-list", key, "定时任务 查看我的任务", origin="operator"))
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.route, "command")
        self.assertIn("u1，您当前有1个任务：", result.reply)
        self.assertIn("第1个任务：", result.reply)
        self.assertIn("执行时间：2026-09-05 19:03:32（北京时间）", result.reply)
        self.assertIn("如果需要删除某个任务，请告诉我任务ID。", result.reply)
        self.assertNotIn("**", result.reply)
        self.assertNotIn("```", result.reply)
        self.assertEqual(fake.requests, [])
        self.assertEqual(len(sender.requests), 1)

    def test_schedule_delete_is_a_deterministic_plain_text_reply(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("personal", "p")
        task = runtime.scheduler.create(
            key,
            name="起身活动",
            reminder_text="时间到了，起来动一下吧！",
            schedule_type="once",
            run_at=datetime(2026, 9, 5, 11, 4, 56, tzinfo=timezone.utc),
            now=datetime(2026, 9, 5, 11, 0, tzinfo=timezone.utc),
        )
        result = runtime.handle(make_message("schedule-delete", key, f"定时任务 取消任务 {task.task_id}", origin="operator"))
        self.assertEqual(result.reply, f"已取消定时任务。任务ID：{task.task_id}")
        self.assertEqual(runtime.scheduler.list(key), ())
        self.assertEqual(fake.requests, [])
        self.assertEqual(len(sender.requests), 1)

    def test_work_command_fails_when_model_does_not_execute_a_schedule_tool(self):
        runtime, fake, sender = make_runtime(self)
        result = runtime.handle(make_message(
            "work-no-tool",
            ConversationKey("personal", "p"),
            "定时任务 明天下午提醒我提交报告",
            origin="operator",
        ))
        self.assertEqual(result.status, "failed")
        self.assertIn("没有成功执行日程工具", result.error)
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(sender.requests, [])

    def test_work_command_fails_when_schedule_tool_rejects_arguments(self):
        provider = FakeAIProvider(responses=(
            AIResponse(
                "",
                "fake",
                "fake",
                tool_calls=(ToolCall("bad-schedule", "schedule_create", '{"schedule_type":"once"}'),),
            ),
            AIResponse("已经创建。", "fake", "fake"),
        ))
        runtime, _fake, sender = make_runtime(self, ai_provider=provider)
        result = runtime.handle(make_message(
            "work-bad-tool",
            ConversationKey("personal", "p"),
            "定时任务 明天下午提醒我提交报告",
            origin="operator",
        ))
        self.assertEqual(result.status, "failed")
        self.assertIn("没有成功执行日程工具", result.error)
        self.assertEqual(sender.requests, [])

    def test_stop_cancels_active_turn_and_discards_late_ai_result(self):
        class BlockingProvider:
            name = "blocking"

            def __init__(self):
                self.requests = []
                self.started = threading.Event()
                self.release = threading.Event()

            def generate(self, request, *, timeout=None):
                self.requests.append(request)
                self.started.set()
                self.release.wait(2)
                return AIResponse("迟到回复", "fake", self.name)

        provider = BlockingProvider()
        runtime, _fake, sender = make_runtime(self, ai_provider=provider)
        key = ConversationKey("personal", "p")
        settled = {}

        worker = threading.Thread(target=lambda: settled.setdefault("reply", runtime.handle(make_message("slow", key, "慢问题"))))
        worker.start()
        self.assertTrue(provider.started.wait(1))
        stop = runtime.handle(make_message("stop", key, "/stop", origin="operator"))
        provider.release.set()
        worker.join(2)

        self.assertFalse(worker.is_alive())
        self.assertEqual(stop.reply, "已停止当前会话的回复生成。")
        self.assertEqual(settled["reply"].status, "cancelled")
        self.assertNotIn("迟到回复", [request.text for request in sender.requests])

    def test_stop_without_active_turn_reports_current_state(self):
        runtime, fake, sender = make_runtime(self)
        result = runtime.handle(make_message("stop-idle", ConversationKey("personal", "p"), "/stop", origin="operator"))
        self.assertEqual(result.reply, "当前会话没有正在生成的回复。")
        self.assertEqual(fake.requests, [])
        self.assertEqual(len(sender.requests), 1)

    def test_different_conversations_generate_in_parallel(self):
        class ParallelProvider:
            name = "parallel"

            def __init__(self):
                self.requests = []
                self.barrier = threading.Barrier(2)

            def generate(self, request, *, timeout=None):
                self.requests.append(request)
                self.barrier.wait(2)
                return AIResponse(f"回复-{request.conversation.conversation_id}", "fake", self.name)

        provider = ParallelProvider()
        runtime, _fake, sender = make_runtime(self, ai_provider=provider)
        first = ConversationKey("personal", "p")
        second = ConversationKey("personal", "p1")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = tuple(pool.map(runtime.handle, (make_message("one", first, "一"), make_message("two", second, "二"))))
        self.assertEqual({result.reply for result in results}, {"回复-p", "回复-p1"})
        self.assertEqual({request.conversation for request in sender.requests}, {first, second})

    def test_ai_switch_can_disable_remote_reply(self):
        runtime, fake, sender = make_runtime(self, ai_enabled=False)
        result = runtime.handle(make_message("disabled", ConversationKey("personal", "p"), "问题"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "ai_disabled")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_scheduled_message_uses_the_delivery_queue(self):
        now = datetime.now(timezone.utc)
        scheduler = Scheduler(clock=lambda: now)
        runtime, _fake, sender = make_runtime(self, scheduler=scheduler)
        key = ConversationKey("personal", "p")
        scheduler.create(
            key,
            name="定时提醒",
            reminder_text="定时提醒",
            schedule_type="once",
            run_at=now,
            now=now,
        )
        self.assertEqual(len(runtime.run_scheduled()), 1)
        self.assertEqual([request.text for request in sender.requests], ["EHOMEBOT 定时任务（p）：定时提醒"])
        delivery = runtime.delivery.list_deliveries()[0]
        self.assertEqual(delivery["status"], "sent")
        self.assertEqual(delivery["scheduled"], 1)
        self.assertEqual(_fake.requests, [])

    def test_scheduled_message_uses_configured_prefix(self):
        now = datetime.now(timezone.utc)
        scheduler = Scheduler(clock=lambda: now)
        runtime, _fake, sender = make_runtime(
            self,
            scheduler=scheduler,
            runtime_options={"scheduled_message_prefix": "我的定时任务"},
        )
        key = ConversationKey("personal", "p")
        scheduler.create(key, name="任务", reminder_text="提醒内容", schedule_type="once", run_at=now, now=now)
        runtime.run_scheduled()
        self.assertEqual(sender.requests[0].text, "我的定时任务（p）：提醒内容")

    def test_repeating_schedule_creates_a_distinct_delivery_for_each_due_time(self):
        current = [datetime(2026, 9, 5, 0, 0, tzinfo=timezone.utc)]
        scheduler = Scheduler(clock=lambda: current[0])
        runtime, _fake, sender = make_runtime(self, scheduler=scheduler)
        key = ConversationKey("personal", "p")
        scheduler.create(
            key,
            name="重复提醒",
            reminder_text="重复提醒",
            schedule_type="interval",
            interval_minutes=1,
            now=current[0],
        )
        current[0] += timedelta(minutes=1)
        runtime.run_scheduled()
        current[0] += timedelta(minutes=1)
        runtime.run_scheduled()
        self.assertEqual([request.text for request in sender.requests], ["EHOMEBOT 定时任务（p）：重复提醒", "EHOMEBOT 定时任务（p）：重复提醒"])
        self.assertEqual(len({request.delivery_id for request in sender.requests}), 2)


if __name__ == "__main__":
    unittest.main()
