import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from channels.fake import CallbackOutboundSender
from core.contracts import Attachment, ConversationKey, InboundMessage
from features.phrases import FakePhraseProvider
from policy.config import GroupRule, KeywordRule
from tests.support.runtime_factory import make_message, make_runtime
from ai.providers.fake import FakeAIProvider


class RuntimeTests(unittest.TestCase):
    def test_personal_and_group_context_are_isolated(self):
        runtime, fake, _sender = make_runtime(self)
        personal = ConversationKey("personal", "p1")
        group = ConversationKey("group", "g1")
        self.assertEqual(runtime.handle(make_message("p-1", personal, "个人问题")).status, "completed")
        self.assertEqual(runtime.handle(make_message("g-1", group, "群问题")).status, "completed")
        self.assertEqual([request.conversation for request in fake.requests], [personal, group])
        self.assertNotEqual(fake.requests[0].conversation, fake.requests[1].conversation)

    def test_duplicate_message_is_processed_once_and_bot_message_ignored(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("personal", "p1")
        first = runtime.handle(make_message("same", key, "你好"))
        duplicate = runtime.handle(make_message("same", key, "你好"))
        bot = runtime.handle(InboundMessage("bot-1", key, "bot", text="回复", is_from_bot=True))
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

    def test_policy_whitelist_blacklist_and_group_mention(self):
        options = {"whitelist": frozenset({"allowed"}), "blacklist": frozenset({"blocked"}), "groups": {"g": GroupRule(True, True)}}
        runtime, fake, _sender = make_runtime(self, **options)
        group = ConversationKey("group", "g")
        self.assertEqual(runtime.handle(make_message("a", group, "问题", sender="allowed")).status, "ignored")
        self.assertEqual(runtime.handle(make_message("b", group, "问题", sender="blocked", mentioned=True)).status, "ignored")
        self.assertEqual(runtime.handle(make_message("c", group, "问题", sender="allowed", mentioned=True)).status, "completed")
        self.assertEqual(len(fake.requests), 1)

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
        image = InboundMessage("image", key, "看图", text="看图", attachments=(Attachment("image", uri="data:image/png;base64,AA"),))
        self.assertEqual(runtime.handle(image).status, "completed")
        self.assertEqual(fake.requests[0].attachments[0].kind, "image")
        unsupported = InboundMessage("archive", key, "u", text="文件", attachments=(Attachment("unknown", name="x.bin"),))
        failed = runtime.handle(unsupported)
        self.assertEqual(failed.status, "failed")
        self.assertIn("不支持", failed.error)


if __name__ == "__main__":
    unittest.main()
