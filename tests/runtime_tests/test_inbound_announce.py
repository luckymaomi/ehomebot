import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from core.contracts import ConversationKey
from core.inbound_announce import InboundAnnounceSettings, InboundAnnouncer, build_inbound_utterance
from tests.support.runtime_fakes import make_message, make_runtime


class RecordingSpeak:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def __call__(self, utterance: str, voice: str) -> None:
        self.calls.append((utterance, voice))


class InboundAnnounceTests(unittest.TestCase):
    def test_utterance_uses_personal_preface_and_full_text(self):
        message = make_message(
            "m1",
            ConversationKey("personal", "p"),
            "完整正文不要截断",
            sender="张三",
        )
        self.assertEqual(
            build_inbound_utterance(message),
            "张三说：完整正文不要截断",
        )

    def test_utterance_uses_group_preface(self):
        message = make_message(
            "m2",
            ConversationKey("group", "g"),
            "群里说一句",
            sender="李四",
        )
        self.assertEqual(
            build_inbound_utterance(message),
            "李四说：群里说一句",
        )

    def test_default_personal_scope_announces_any_personal_inbound_not_group_or_outbound(self):
        speak = RecordingSpeak()
        announcer = InboundAnnouncer(
            InboundAnnounceSettings(enabled=True, scope="personal", voice="zh-CN-YunxiNeural"),
            speak=speak,
        )
        self.addCleanup(announcer.close)
        runtime, _fake, _sender = make_runtime(
            self,
            inbound_announcer=announcer,
            runtime_options={"inbound_tts": InboundAnnounceSettings(enabled=True, scope="personal")},
            personal_allowlist=(),
        )

        personal = ConversationKey("personal", "anyone")
        group = ConversationKey("group", "g")
        runtime.handle(make_message("in-1", personal, "你好啊", sender="王五"))
        runtime.handle(make_message("group-1", group, "群消息", sender="王五"))
        runtime.handle(make_message("out-1", personal, "本人发出", sender="bot", origin="operator"))

        self._wait_for(lambda: len(speak.calls) >= 1)
        self.assertEqual(len(speak.calls), 1)
        self.assertEqual(speak.calls[0][0], "王五说：你好啊")
        self.assertEqual(speak.calls[0][1], "zh-CN-YunxiNeural")

    def test_personal_and_group_scope_announces_both(self):
        speak = RecordingSpeak()
        settings = InboundAnnounceSettings(enabled=True, scope="personal_and_group")
        announcer = InboundAnnouncer(settings, speak=speak)
        self.addCleanup(announcer.close)
        runtime, _fake, _sender = make_runtime(
            self,
            inbound_announcer=announcer,
            runtime_options={"inbound_tts": settings},
        )

        runtime.handle(make_message("p1", ConversationKey("personal", "p"), "私聊", sender="甲"))
        runtime.handle(make_message("g1", ConversationKey("group", "g"), "群聊", sender="乙"))
        self._wait_for(lambda: len(speak.calls) >= 2)
        self.assertEqual(
            [item[0] for item in speak.calls],
            [
                "甲说：私聊",
                "乙说：群聊",
            ],
        )

    def test_allowlist_scope_only_announces_allowlisted_conversations(self):
        speak = RecordingSpeak()
        settings = InboundAnnounceSettings(enabled=True, scope="allowlist")
        announcer = InboundAnnouncer(settings, speak=speak)
        self.addCleanup(announcer.close)
        runtime, _fake, _sender = make_runtime(
            self,
            inbound_announcer=announcer,
            runtime_options={"inbound_tts": settings},
        )

        runtime.handle(make_message("ok", ConversationKey("personal", "p"), "白名单", sender="甲"))
        runtime.handle(make_message("skip", ConversationKey("personal", "other"), "非白名单", sender="乙"))
        self._wait_for(lambda: len(speak.calls) >= 1)
        time.sleep(0.1)
        self.assertEqual(len(speak.calls), 1)
        self.assertEqual(speak.calls[0][0], "甲说：白名单")

    def test_disabled_announcer_skips_speech(self):
        speak = RecordingSpeak()
        settings = InboundAnnounceSettings(enabled=False)
        announcer = InboundAnnouncer(settings, speak=speak)
        self.addCleanup(announcer.close)
        runtime, _fake, _sender = make_runtime(
            self,
            inbound_announcer=announcer,
            runtime_options={"inbound_tts": settings},
        )
        runtime.handle(make_message("off", ConversationKey("personal", "p"), "不应播报", sender="甲"))
        time.sleep(0.2)
        self.assertEqual(speak.calls, [])

    def test_self_sender_messages_are_not_announced(self):
        speak = RecordingSpeak()
        settings = InboundAnnounceSettings(enabled=True, scope="personal")
        announcer = InboundAnnouncer(settings, self_user_id="bot-user", speak=speak)
        self.addCleanup(announcer.close)
        runtime, _fake, _sender = make_runtime(
            self,
            inbound_announcer=announcer,
            bot_user_id="bot-user",
            runtime_options={"inbound_tts": settings},
        )
        runtime.handle(
            make_message(
                "self-echo",
                ConversationKey("personal", "bot-user"),
                "自己回传",
                sender="bot-user",
            )
        )
        runtime.handle(
            make_message(
                "other",
                ConversationKey("personal", "p"),
                "别人发的",
                sender="friend",
            )
        )
        self._wait_for(lambda: len(speak.calls) >= 1)
        time.sleep(0.1)
        self.assertEqual(speak.calls, [("friend说：别人发的", "zh-CN-YunxiNeural")])

    def test_file_and_image_payloads_announce_kind_only(self):
        speak = RecordingSpeak()
        settings = InboundAnnounceSettings(enabled=True, scope="personal")
        announcer = InboundAnnouncer(settings, speak=speak)
        self.addCleanup(announcer.close)
        runtime, _fake, _sender = make_runtime(
            self,
            inbound_announcer=announcer,
            runtime_options={"inbound_tts": settings},
        )
        file_payload = (
            '{"type":1,"body":{"fileToken":"388037803275633083172466ei26",'
            '"fileName":"蒋仲春培训记录-训练经历导出.xlsx","fileSize":23965}}'
        )
        runtime.handle(
            make_message(
                "file-1",
                ConversationKey("personal", "p"),
                file_payload,
                sender="群组管理员",
            )
        )
        runtime.handle(
            make_message(
                "image-1",
                ConversationKey("personal", "p"),
                "9f0e1a4068f08f45813a161665f62c52.jpg9f0e13177677434527609649eim2",
                sender="同事",
            )
        )
        self._wait_for(lambda: len(speak.calls) >= 2)
        self.assertEqual(
            [item[0] for item in speak.calls],
            [
                "群组管理员发来文件",
                "同事发来图片",
            ],
        )

    def _wait_for(self, predicate, timeout: float = 2.0) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return
            time.sleep(0.02)
        self.fail("timed out waiting for inbound announce")


if __name__ == "__main__":
    unittest.main()
