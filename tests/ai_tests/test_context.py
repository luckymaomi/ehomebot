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
    def test_recent_history_window_is_configurable(self):
        now = datetime.now(timezone.utc)
        key = ConversationKey("personal", "window")
        history = InMemoryHistoryProvider([
            HistoryMessage(key, "old", "u", "甲", "旧", now),
            HistoryMessage(key, "middle", "u", "甲", "中", now),
            HistoryMessage(key, "new", "u", "甲", "新", now),
        ])
        snapshot = ContextManager(history, ShortTermMemory(), history_limit=2, memory_limit=2).build(key)
        self.assertEqual([item.message_id for item in snapshot.messages], ["middle", "new"])

    def test_context_keeps_conversations_separate_and_reports_compression(self):
        now = datetime.now(timezone.utc)
        p1 = ConversationKey("personal", "p1")
        p2 = ConversationKey("personal", "p2")
        history = InMemoryHistoryProvider([
            HistoryMessage(p1, "a", "u", "甲", "a" * 2000, now),
            HistoryMessage(p2, "b", "u", "乙", "b" * 2000, now),
        ])
        memory = ShortTermMemory()
        manager = ContextManager(history, memory, budget_tokens=30, history_limit=10, memory_limit=10, max_context_messages=10)
        first = manager.build(p1)
        second = manager.build(p2)
        self.assertTrue(first.compressed)
        self.assertEqual(first.conversation, p1)
        self.assertEqual(second.conversation, p2)
        self.assertTrue(all(item.conversation == p1 for item in first.messages))

    def test_zero_context_window_does_not_load_history_or_memory(self):
        now = datetime.now(timezone.utc)
        key = ConversationKey("personal", "zero")
        history = InMemoryHistoryProvider([HistoryMessage(key, "old", "u", "甲", "旧", now)])
        memory = ShortTermMemory()
        memory.add(HistoryMessage(key, "memory", "u", "甲", "记忆", now))
        snapshot = ContextManager(history, memory, history_limit=0, memory_limit=0, max_context_messages=0).build(key)
        self.assertEqual(snapshot.messages, ())

    def test_context_window_limits_merged_history_and_memory(self):
        now = datetime.now(timezone.utc)
        key = ConversationKey("personal", "merged-window")
        history = InMemoryHistoryProvider([
            HistoryMessage(key, "history-1", "u", "甲", "一", now),
            HistoryMessage(key, "history-2", "u", "甲", "二", now),
        ])
        memory = ShortTermMemory()
        memory.add(HistoryMessage(key, "memory-1", "u", "甲", "三", now))
        memory.add(HistoryMessage(key, "memory-2", "u", "甲", "四", now))
        snapshot = ContextManager(history, memory, history_limit=10, memory_limit=10, max_context_messages=2).build(key)
        self.assertEqual(len(snapshot.messages), 2)


if __name__ == "__main__":
    unittest.main()
