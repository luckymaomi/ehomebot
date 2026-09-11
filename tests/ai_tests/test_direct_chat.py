import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.agent.service import AIService
from ai.contracts import ProviderResponse, ToolCall
from ai.models.catalog import ModelCatalog, ModelDefinition
from ai.providers.fake import FakeAIProvider
from ai.tools.registry import ToolDefinition, ToolRegistry
from core.contracts import Actor, CanonicalMessage, ConversationKey
from core.errors import AIError


def _catalog() -> ModelCatalog:
    definition = ModelDefinition(
        "fake",
        "fake",
        "fake-model",
        "https://example.invalid/chat/completions",
    )
    return ModelCatalog({"fake": definition}, "fake")


def _message(text: str, sequence: int) -> CanonicalMessage:
    return CanonicalMessage(
        f"m{sequence}",
        ConversationKey("personal", "p1"),
        Actor("u1", "用户"),
        "inbound",
        "remote",
        text,
    )


class DirectChatTests(unittest.TestCase):
    def test_each_request_contains_only_the_current_turn_and_discards_transcript(self):
        provider = FakeAIProvider(responses=(
            ProviderResponse("答一", "fake-model", "fake"),
            ProviderResponse("答二", "fake-model", "fake"),
            ProviderResponse("答三", "fake-model", "fake"),
            ProviderResponse("答四", "fake-model", "fake"),
        ))
        tools = ToolRegistry((ToolDefinition(
            "lookup", "读取证据", {"type": "object"}, lambda _arguments, _context: "不应调用"
        ),))
        ai = AIService(_catalog(), {"fake": provider}, tools=tools, execution_mode="direct_chat")
        self.addCleanup(ai.close)

        for sequence, question in enumerate(("问一", "问二", "问三", "问四"), 1):
            ai.generate(_message(question, sequence), runtime_facts=("不应进入直接聊天",), tools=tools)

        self.assertEqual(
            [[(item.role, item.content) for item in request.messages] for request in provider.requests],
            [[("user", "问一")], [("user", "问二")], [("user", "问三")], [("user", "问四")]],
        )
        self.assertEqual(ai.transcript.load(ConversationKey("personal", "p1")), ())
        for request in provider.requests:
            self.assertEqual(request.tools, ())
            self.assertEqual(request.system_layers.runtime_facts, ())
            self.assertEqual(request.system_layers.skill_index, ())
            self.assertEqual([item.name for item in request.system_layers.static_rules], ["Chat rules"])

    def test_direct_chat_rejects_provider_tool_calls(self):
        provider = FakeAIProvider(responses=(
            ProviderResponse("", "fake-model", "fake", (ToolCall("call-1", "lookup", "{}"),)),
        ))
        ai = AIService(_catalog(), {"fake": provider}, execution_mode="direct_chat")
        self.addCleanup(ai.close)

        with self.assertRaises(AIError) as raised:
            ai.generate(_message("问题", 1))

        self.assertEqual(raised.exception.code, "direct_chat_tool_calls")
        self.assertEqual(provider.requests[0].tools, ())


if __name__ == "__main__":
    unittest.main()
