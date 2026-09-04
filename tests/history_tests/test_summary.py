import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.agent.service import AIService
from ai.models.catalog import ModelCatalog
from ai.providers.fake import FakeAIProvider
from core.contracts import AIResponse, ConversationKey, HistoryMessage, InboundMessage, ToolCall
from core.runtime import BotRuntime
from history.providers import InMemoryHistoryProvider
from history.summary import MessageSummaryService
from channels.fake import CallbackOutboundSender
from app.config.schema import AppConfig, RuntimeSettings
from policy.config import PolicyConfig


class SummaryTests(unittest.TestCase):
    def test_offline_summary_filters_time_range(self):
        key = ConversationKey("group", "g")
        now = datetime.now(timezone.utc)
        history = InMemoryHistoryProvider([
            HistoryMessage(key, "old", "u", "甲", "旧消息", now - timedelta(days=5)),
            HistoryMessage(key, "new", "u", "甲", "新消息", now - timedelta(days=1)),
        ])
        fake = FakeAIProvider("主题：新消息")
        ai = AIService(ModelCatalog(definitions={}, active_model="fake"), {"fake": fake})
        summary = MessageSummaryService(history, ai, default_days=3)
        self.assertEqual(summary.summarize(key, "3天"), "主题：新消息")
        self.assertIn("新消息", fake.requests[0].prompt)
        self.assertNotIn("旧消息", fake.requests[0].prompt)

    def test_runtime_summary_uses_history_tool_and_delivery_queue(self):
        key = ConversationKey("personal", "p")
        fake = FakeAIProvider(responses=(
            AIResponse("", "fake", "fake", tool_calls=(ToolCall("h", "history_query", '{"days":30}'),)),
            AIResponse("近况总结", "fake", "fake"),
        ))
        with tempfile.TemporaryDirectory() as directory:
            config = AppConfig(runtime=RuntimeSettings(database_path=Path(directory) / "runtime.db"), policy=PolicyConfig(), models=ModelCatalog(definitions={}, active_model="fake"))
            ai = AIService(config.models, {"fake": fake})
            sender = CallbackOutboundSender()
            runtime = BotRuntime(config, ai=ai, sender=sender)
            self.addCleanup(runtime.close)
            result = runtime.handle(InboundMessage("s", key, "u", text="/总结 30天"))
            runtime.close()
        self.assertEqual(result.route, "summary")
        self.assertEqual(result.reply, "近况总结")
        self.assertEqual(sender.requests[0].text, "近况总结")
        self.assertEqual(fake.requests[1].tool_replay[0].calls[0].name, "history_query")


if __name__ == "__main__":
    unittest.main()
