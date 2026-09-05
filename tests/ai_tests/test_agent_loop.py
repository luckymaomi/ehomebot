import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.agent.service import AIService
from ai.models.catalog import ModelCatalog
from ai.providers.fake import FakeAIProvider
from core.contracts import AIRequest, AIResponse, ConversationKey, HistoryMessage, RuntimeEvent, ToolCall
from history.providers import InMemoryHistoryProvider
from history.tool import HistoryQueryTool
from ai.tools.registry import ToolRegistry


class AgentLoopTests(unittest.TestCase):
    class EventSink:
        def __init__(self):
            self.events = []

        def publish(self, event):
            self.events.append(event)

    def test_tool_call_is_replayed_as_assistant_and_tool_messages(self):
        key = ConversationKey("personal", "p1")
        now = datetime.now(timezone.utc)
        history = InMemoryHistoryProvider([HistoryMessage(key, "m1", "u", "刘玉琨", "讨论计划", now - timedelta(hours=1))])
        tool = HistoryQueryTool(history, max_messages=20)
        registry = ToolRegistry((tool.definition,))
        first = AIResponse("", "fake", "fake", tool_calls=(ToolCall("call-1", "history_query", '{"days":3}'),))
        provider = FakeAIProvider(responses=(first, AIResponse("总结完成", "fake", "fake")))
        ai = AIService(ModelCatalog(definitions={}, active_model="fake"), {"fake": provider}, tools=registry)
        sink = self.EventSink()
        response = ai.generate(AIRequest(key, None, "请总结", purpose="summary"), tool_defaults={"days": 3}, event_sink=sink)
        self.assertEqual(response.text, "总结完成")
        self.assertEqual(len(response.tool_trace), 1)
        self.assertTrue(response.tool_trace[0].ok)
        self.assertEqual(len(provider.requests), 2)
        self.assertEqual(len(provider.requests[1].tool_replay), 1)
        self.assertEqual(provider.requests[1].tool_replay[0].calls[0].name, "history_query")
        output = json.loads(provider.requests[1].tool_replay[0].results[0].output)
        self.assertEqual(output["count"], 1)
        self.assertEqual(
            [event.kind for event in sink.events],
            ["model_wait_started", "model_wait_finished", "tool_started", "tool_finished", "model_wait_started", "model_wait_finished"],
        )

    def test_tool_failure_publishes_real_failure_event(self):
        key = ConversationKey("personal", "p1")
        provider = FakeAIProvider(responses=(
            AIResponse("", "fake", "fake", tool_calls=(ToolCall("call-1", "missing", "{}"),)),
            AIResponse("已处理", "fake", "fake"),
        ))
        sink = self.EventSink()
        ai = AIService(ModelCatalog(definitions={}, active_model="fake"), {"fake": provider}, tools=ToolRegistry())
        ai.generate(AIRequest(key, None, "执行", purpose="reply"), event_sink=sink)
        failures = [event for event in sink.events if event.kind == "tool_failed"]
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0].tool_name, "missing")
        self.assertFalse(failures[0].ok)

    def test_tool_failure_is_visible_and_loop_can_finish(self):
        key = ConversationKey("personal", "p1")
        first = AIResponse("", "fake", "fake", tool_calls=(ToolCall("call-1", "missing", "{}"),))
        provider = FakeAIProvider(responses=(first, AIResponse("工具失败已说明", "fake", "fake")))
        ai = AIService(ModelCatalog(definitions={}, active_model="fake"), {"fake": provider}, tools=ToolRegistry())
        response = ai.generate(AIRequest(key, None, "执行", purpose="reply"))
        self.assertEqual(response.text, "工具失败已说明")
        self.assertFalse(response.tool_trace[0].ok)
        self.assertIn("unknown tool", response.tool_trace[0].output)

    def test_tool_round_limit_is_explicit(self):
        call = AIResponse("", "fake", "fake", tool_calls=(ToolCall("call", "missing", "{}"),))
        provider = FakeAIProvider(responses=(call, call))
        ai = AIService(ModelCatalog(definitions={}, active_model="fake"), {"fake": provider}, tools=ToolRegistry(), max_tool_rounds=1)
        with self.assertRaisesRegex(Exception, "轮次"):
            ai.generate(AIRequest(ConversationKey("personal", "p"), None, "执行"))


if __name__ == "__main__":
    unittest.main()
