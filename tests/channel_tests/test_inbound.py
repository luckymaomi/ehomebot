import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from channels.inbound.eim import message_from_msgnotice
from core.contracts import ConversationKey


class InboundAdapterTests(unittest.TestCase):
    def test_msgnotice_maps_personal_and_group(self):
        personal = message_from_msgnotice({"event": "inbound_message", "session_type": 0, "sender_id": "u", "message_id": "m", "text": "hi"})
        group = message_from_msgnotice({"event": "inbound_message", "session_type": 1, "session_id": "g", "sender_id": "u", "message_id": "g-m", "text": "hi"})
        self.assertEqual(personal.conversation, ConversationKey("personal", "u"))
        self.assertEqual(group.conversation, ConversationKey("group", "g"))

    def test_group_text_detects_bot_mention_from_display_name(self):
        message = message_from_msgnotice(
            {"event": "inbound_message", "session_type": 1, "session_id": "g", "sender_id": "u", "message_id": "g-m", "text": "@EhomeBot 请总结"},
            bot_name="EhomeBot",
        )
        self.assertTrue(message.mentioned_bot)

    def test_msgnotice_accepts_the_two_chat_session_types(self):
        with self.assertRaisesRegex(ValueError, "MSGNOTICE"):
            message_from_msgnotice({"session_type": 3, "message_id": "system"})


if __name__ == "__main__":
    unittest.main()
