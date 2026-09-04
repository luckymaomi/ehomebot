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


if __name__ == "__main__":
    unittest.main()
