import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from channels.fake import CallbackOutboundSender
from core.contracts import AIResponse, Attachment, ConversationKey
from features.phrases import FakePhraseProvider
from policy.config import AllowlistEntry, KeywordRule
from scheduler.service import Scheduler
from tests.support.runtime_factory import make_message, make_runtime
from ai.providers.fake import FakeAIProvider


class RuntimeTests(unittest.TestCase):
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

    def test_love_diary_keyword_uses_phrase_provider_before_ai(self):
        phrase = FakePhraseProvider("来自服务的情话")
        runtime, fake, sender = make_runtime(self, phrase_provider=phrase)
        result = runtime.handle(make_message("love", ConversationKey("personal", "p"), "舔狗日记"))
        self.assertEqual(result.route, "phrase")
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

    def test_bot_account_can_trigger_deterministic_commands_without_reply_loop(self):
        phrase = FakePhraseProvider("自己触发的情话")
        runtime, fake, sender = make_runtime(self, phrase_provider=phrase)
        key = ConversationKey("personal", "not-whitelisted")
        result = runtime.handle(make_message("bot-command", key, "舔狗日记", sender="bot", origin="operator"))
        ignored = runtime.handle(make_message("bot-reply", key, "自己触发的情话", sender="bot", origin="automation"))
        self.assertEqual(result.route, "phrase")
        self.assertEqual(ignored.status, "ignored")
        self.assertEqual(fake.requests, [])
        self.assertEqual([item.text for item in sender.requests], ["自己触发的情话"])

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
        result = runtime.handle(make_message("operator-plain", ConversationKey("personal", "outside"), "普通聊天", origin="operator"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "operator_non_command")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_summary_command_accepts_compact_day_syntax(self):
        runtime, fake, _sender = make_runtime(self)
        result = runtime.handle(make_message("summary", ConversationKey("personal", "p"), "/总结3天"))
        self.assertEqual(result.route, "summary")
        self.assertEqual(fake.requests[0].purpose, "summary")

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
        result = runtime.handle(make_message("stop-idle", ConversationKey("personal", "any"), "/stop", origin="operator"))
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
        scheduler = Scheduler()
        runtime, _fake, sender = make_runtime(self, scheduler=scheduler)
        key = ConversationKey("personal", "p")
        scheduler.create(key, "定时提醒", datetime.now(timezone.utc) - timedelta(seconds=1))
        self.assertEqual(len(runtime.run_scheduled()), 1)
        self.assertEqual([request.text for request in sender.requests], ["定时提醒"])
        delivery = runtime.delivery.list_deliveries()[0]
        self.assertEqual(delivery["status"], "sent")
        self.assertEqual(delivery["scheduled"], 1)

    def test_repeating_schedule_creates_a_distinct_delivery_for_each_due_time(self):
        scheduler = Scheduler()
        runtime, _fake, sender = make_runtime(self, scheduler=scheduler)
        key = ConversationKey("personal", "p")
        job = scheduler.create(
            key,
            "重复提醒",
            datetime.now(timezone.utc) - timedelta(seconds=2),
            repeat_seconds=1,
            job_id="repeat",
        )
        runtime.run_scheduled()
        job.run_at = datetime.now(timezone.utc) - timedelta(milliseconds=1)
        runtime.run_scheduled()
        self.assertEqual([request.text for request in sender.requests], ["重复提醒", "重复提醒"])
        self.assertEqual(len({request.delivery_id for request in sender.requests}), 2)


if __name__ == "__main__":
    unittest.main()
