import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from core.contracts import RuntimeEvent
from observability.logger import EventLogger


class ObservabilityTests(unittest.TestCase):
    def test_event_log_keeps_complete_local_message_and_tool_output(self):
        events = []
        EventLogger(callback=events.append).publish(RuntimeEvent(
            "reply_generated",
            text="聊天正文",
            data={"output": "工具结果"},
        ))
        record = events[0]
        self.assertEqual(record.text, "聊天正文")
        self.assertEqual(record.data["output"], "工具结果")


if __name__ == "__main__":
    unittest.main()
