import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.context.manager import ContextManager
from ai.memory.store import ShortTermMemory
from core.contracts import ConversationKey, HistoryMessage
from history.providers import InMemoryHistoryProvider


class ContextStressTests(unittest.TestCase):
    def test_large_history_is_bounded_without_crossing_conversations(self):
        now = datetime.now(timezone.utc)
        key = ConversationKey("group", "stress")
        other = ConversationKey("group", "other")
        rows = [HistoryMessage(key, f"m-{index}", "u", "成员", "数据" * 300, now - timedelta(seconds=index)) for index in range(1500)]
        rows.append(HistoryMessage(other, "other", "x", "其他", "不应出现", now))
        manager = ContextManager(InMemoryHistoryProvider(rows), ShortTermMemory(), budget_tokens=128000, history_limit=1000, memory_limit=2000, max_context_messages=10000)
        snapshot = manager.build(key)
        self.assertLessEqual(snapshot.estimated_tokens, 128000)
        self.assertTrue(all(item.conversation == key for item in snapshot.messages))
        self.assertGreater(len(snapshot.messages), 700)


if __name__ == "__main__":
    unittest.main()
