import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.agent.service import AIService
from ai.models.catalog import ModelCatalog
from ai.prompt.builder import PromptBuilder
from ai.providers.fake import FakeAIProvider
from core.contracts import AIResponse, ConversationKey, HistoryMessage, MessageEvent, ToolCall
from core.runtime import BotRuntime
from history.feature import HistoryFeature, HistoryFilter
from history.providers import InMemoryHistoryProvider
from history.summary import MessageSummaryService
from history.tool import HistoryQueryTool
from ai.tools.registry import ToolContext
from channels.fake import CallbackOutboundSender
from app.config.schema import AppConfig, RuntimeSettings
from policy.config import AllowlistEntry, PolicyConfig


class SummaryTests(unittest.TestCase):
    def test_default_prompt_requires_detailed_specific_plain_text(self):
        prompt = PromptBuilder().config.summary
        self.assertIn("内容详细、表述具体", prompt)
        self.assertIn("关键人物、事件、时间、决定、原因、结果和待办", prompt)
        self.assertIn("禁止使用 Markdown、标题、列表、编号或分段", prompt)
        self.assertNotIn("自然、活泼", prompt)

    def test_summary_range_accepts_variable_days_and_all_history(self):
        service = MessageSummaryService(InMemoryHistoryProvider(), AIService(ModelCatalog(definitions={}, active_model="fake"), {"fake": FakeAIProvider("ok")}), default_days=3)
        self.assertEqual(service.parse_days("1天"), 1)
        self.assertEqual(service.parse_days("10天"), 10)
        self.assertIsNone(service.parse_days("全部"))

    def test_history_tool_can_query_all_available_history(self):
        key = ConversationKey("personal", "all")
        now = datetime.now(timezone.utc)
        history = InMemoryHistoryProvider([HistoryMessage(key, "old", "u", "甲", "很早的消息", now - timedelta(days=365))])
        output = HistoryQueryTool(history).execute({"all_history": True}, ToolContext(key, {}))
        self.assertEqual(json.loads(output)["count"], 1)

    def test_history_tool_excludes_the_summary_trigger_message(self):
        key = ConversationKey("personal", "p")
        now = datetime.now(timezone.utc)
        history = InMemoryHistoryProvider([
            HistoryMessage(key, "trigger", "u", "甲", "/总结 3天", now - timedelta(minutes=1)),
            HistoryMessage(key, "fact", "u", "甲", "真实内容", now - timedelta(minutes=2)),
        ])
        output = HistoryQueryTool(history).execute(
            {"days": 3},
            ToolContext(key, {"exclude_message_id": "trigger"}),
        )
        self.assertEqual([item["message_id"] for item in json.loads(output)["messages"]], ["fact"])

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

    def test_offline_summary_accepts_all_available_history(self):
        key = ConversationKey("personal", "all-summary")
        now = datetime.now(timezone.utc)
        history = InMemoryHistoryProvider([HistoryMessage(key, "old", "u", "甲", "很早的事实", now - timedelta(days=365))])
        fake = FakeAIProvider("完整总结")
        service = MessageSummaryService(history, AIService(ModelCatalog(definitions={}, active_model="fake"), {"fake": fake}))
        feature = HistoryFeature(history, service)
        criteria = HistoryFilter(key)
        self.assertEqual(feature.summarize(criteria, days=None), "完整总结")
        self.assertIn("很早的事实", fake.requests[0].prompt)

    def test_runtime_summary_uses_history_tool_and_delivery_queue(self):
        key = ConversationKey("personal", "p")
        fake = FakeAIProvider(responses=(
            AIResponse("", "fake", "fake", tool_calls=(ToolCall("h", "history_query", '{"days":30}'),)),
            AIResponse("近况总结", "fake", "fake"),
        ))
        with tempfile.TemporaryDirectory() as directory:
            config = AppConfig(runtime=RuntimeSettings(database_path=Path(directory) / "runtime.db"), policy=PolicyConfig(personal_allowlist=(AllowlistEntry("p"),)), models=ModelCatalog(definitions={}, active_model="fake"))
            ai = AIService(config.models, {"fake": fake})
            sender = CallbackOutboundSender()
            runtime = BotRuntime(config, ai=ai, sender=sender)
            self.addCleanup(runtime.close)
            result = runtime.handle(MessageEvent("s", key, "u", "inbound", "remote", text="/总结 30天"))
            runtime.close()
        self.assertEqual(result.route, "summary")
        self.assertEqual(result.reply, "近况总结")
        self.assertEqual(sender.requests[0].text, "近况总结")
        self.assertEqual(fake.requests[1].tool_replay[0].calls[0].name, "history_query")


if __name__ == "__main__":
    unittest.main()
