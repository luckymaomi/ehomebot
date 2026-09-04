import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.context.manager import ContextManager
from ai.memory.store import ShortTermMemory
from core.contracts import ConversationKey, HistoryMessage
from history.providers import InMemoryHistoryProvider


class ContextTests(unittest.TestCase):
    def test_context_keeps_conversations_separate_and_reports_compression(self):
        now = datetime.now(timezone.utc)
        p1 = ConversationKey("personal", "p1")
        p2 = ConversationKey("personal", "p2")
        history = InMemoryHistoryProvider([
            HistoryMessage(p1, "a", "u", "甲", "a" * 2000, now),
            HistoryMessage(p2, "b", "u", "乙", "b" * 2000, now),
        ])
        memory = ShortTermMemory()
        manager = ContextManager(history, memory, budget_tokens=30, max_messages=10)
        first = manager.build(p1)
        second = manager.build(p2)
        self.assertTrue(first.compressed)
        self.assertEqual(first.conversation, p1)
        self.assertEqual(second.conversation, p2)
        self.assertTrue(all(item.conversation == p1 for item in first.messages))


if __name__ == "__main__":
    unittest.main()
