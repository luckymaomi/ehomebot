import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from observability.logger import EventLogger


class ObservabilityTests(unittest.TestCase):
    def test_event_projection_keeps_lengths_and_hashes_without正文(self):
        events = []
        EventLogger(callback=events.append).emit("reply", text="聊天正文", output="工具结果")
        record = events[0]
        self.assertNotIn("text", record)
        self.assertNotIn("output", record)
        self.assertEqual(record["text_length"], 4)
        self.assertEqual(record["output_length"], 4)
        self.assertTrue(record["text_sha256"])
        self.assertTrue(record["output_sha256"])


if __name__ == "__main__":
    unittest.main()
