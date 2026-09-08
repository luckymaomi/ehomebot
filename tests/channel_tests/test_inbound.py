import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from channels.inbound.eim import message_from_msgnotice
from core.contracts import ConversationKey


class InboundAdapterTests(unittest.TestCase):
    def test_msgnotice_maps_personal_and_group(self):
        personal = message_from_msgnotice({"event": "message_notice", "session_type": 0, "sender_id": "u", "message_id": "m", "text": "hi"})
        group = message_from_msgnotice({"event": "message_notice", "session_type": 1, "session_id": "g", "sender_id": "u", "message_id": "g-m", "text": "hi"})
        self.assertEqual(personal.conversation, ConversationKey("personal", "u"))
        self.assertEqual(group.conversation, ConversationKey("group", "g"))

    def test_group_text_detects_bot_mention_from_display_name(self):
        message = message_from_msgnotice(
            {"event": "message_notice", "session_type": 1, "session_id": "g", "sender_id": "u", "message_id": "g-m", "text": "@EhomeBot 请总结"},
            bot_name="EhomeBot",
        )
        self.assertTrue(message.mentioned_bot)

    def test_mobile_personal_sync_maps_to_operator_and_personal_session(self):
        message = message_from_msgnotice(
            {
                "event": "message_notice",
                "session_type": 3,
                "session_id": "person-2",
                "sender_id": "900",
                "receiver_id": "900",
                "sender_role_id": "900",
                "receiver_role_id": "person-2",
                "message_id": "mobile-personal",
                "text": "/status",
            },
            protocol_user_id="900",
        )

        self.assertEqual(message.conversation, ConversationKey("personal", "person-2"))
        self.assertEqual((message.direction, message.origin), ("outbound", "operator"))

    def test_mobile_group_sync_maps_to_operator_and_group_session(self):
        message = message_from_msgnotice(
            {
                "event": "message_notice",
                "session_type": 4,
                "session_id": "group-2",
                "sender_id": "900",
                "receiver_id": "900",
                "sender_role_id": "900",
                "receiver_role_id": "member-role",
                "message_id": "mobile-group",
                "text": "舔狗日记",
            },
            protocol_user_id="900",
        )

        self.assertEqual(message.conversation, ConversationKey("group", "group-2"))
        self.assertEqual((message.direction, message.origin), ("outbound", "operator"))

    def test_mobile_owner_recall_preserves_type_50_for_personal_and_group_runtime(self):
        samples = (
            (3, "person-2", "person-2", ConversationKey("personal", "person-2")),
            (4, "group-2", "member-role", ConversationKey("group", "group-2")),
        )
        for session_type, session_id, receiver_role_id, expected_conversation in samples:
            with self.subTest(session_type=session_type):
                message = message_from_msgnotice(
                    {
                        "session_type": session_type,
                        "session_id": session_id,
                        "sender_id": "900",
                        "receiver_id": "900",
                        "sender_role_id": "900",
                        "receiver_role_id": receiver_role_id,
                        "message_id": f"mobile-recall-{session_type}",
                        "message_type": 50,
                    },
                    protocol_user_id="900",
                )

                self.assertEqual(message.conversation, expected_conversation)
                self.assertEqual((message.origin, message.message_type), ("operator", "50"))

    def test_mobile_sync_requires_all_confirmed_current_account_fields(self):
        base = {
            "session_type": 3,
            "sender_id": "900",
            "receiver_id": "900",
            "sender_role_id": "900",
            "receiver_role_id": "person-2",
            "message_id": "mobile-personal",
        }
        for field in ("sender_id", "receiver_id", "sender_role_id"):
            with self.subTest(field=field):
                payload = dict(base)
                payload[field] = "forged"
                with self.assertRaisesRegex(ValueError, "当前账号"):
                    message_from_msgnotice(payload, protocol_user_id="900")

    def test_msgnotice_rejects_unverified_session_types(self):
        with self.assertRaisesRegex(ValueError, "MSGNOTICE"):
            message_from_msgnotice({"session_type": 2, "message_id": "system"})


if __name__ == "__main__":
    unittest.main()
