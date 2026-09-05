import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.models.catalog import ModelDefinition
from ai.prompt.builder import PromptBuilder
from ai.transports.openai_compatible import OpenAICompatibleTransport
from core.contracts import AIRequest, ConversationKey, ToolCall, ToolExchange, ToolTrace
from core.errors import AIError


class _Response:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return '{"choices":[{"message":{"content":"完成"}}]}'.encode("utf-8")


class TransportTests(unittest.TestCase):
    def test_health_check_uses_authenticated_models_get_without_completion_body(self):
        definition = ModelDefinition("fake", "fake", "model", "https://example.invalid/v1/chat/completions", api_key="secret")
        transport = OpenAICompatibleTransport(definition, PromptBuilder())
        captured = {}

        def fake_urlopen(req, timeout):
            captured["method"] = req.method
            captured["url"] = req.full_url
            captured["authorization"] = req.get_header("Authorization")
            captured["data"] = req.data
            captured["timeout"] = timeout
            return _Response()

        with patch("ai.transports.openai_compatible.urllib.request.urlopen", side_effect=fake_urlopen):
            transport.health_check(timeout=0.25)
        self.assertEqual(captured, {
            "method": "GET",
            "url": "https://example.invalid/v1/models",
            "authorization": "Bearer secret",
            "data": None,
            "timeout": 0.25,
        })

    def test_tool_schema_and_replay_are_explicit_in_request_body(self):
        definition = ModelDefinition("fake", "fake", "model", "https://example.invalid/chat", api_key="secret")
        transport = OpenAICompatibleTransport(definition, PromptBuilder())
        exchange = ToolExchange(
            (ToolCall("call-1", "history_query", '{"days":3}'),),
            (ToolTrace("call-1", "history_query", '{"days":3}', '{"count":1}', True),),
        )
        request = AIRequest(
            ConversationKey("personal", "p"),
            None,
            "请总结",
            tool_replay=(exchange,),
            tools=({"type": "function", "function": {"name": "history_query", "parameters": {"type": "object"}}},),
        )
        captured = {}

        def fake_urlopen(req, timeout):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            captured["timeout"] = timeout
            return _Response()

        with patch("ai.transports.openai_compatible.urllib.request.urlopen", side_effect=fake_urlopen):
            response = transport.generate(request)
        self.assertEqual(response.text, "完成")
        self.assertEqual(captured["body"]["max_tokens"], definition.max_output_tokens)
        self.assertEqual(captured["body"]["tools"][0]["function"]["name"], "history_query")
        messages = captured["body"]["messages"]
        self.assertEqual(messages[-2]["role"], "assistant")
        self.assertEqual(messages[-1]["role"], "tool")
        self.assertEqual(messages[-1]["tool_call_id"], "call-1")

    def test_personality_is_included_in_each_purpose_system_prompt(self):
        definition = ModelDefinition("fake", "fake", "model", "https://example.invalid/chat", api_key="secret")
        prompts = PromptBuilder()
        transport = OpenAICompatibleTransport(definition, prompts)
        captured = {}

        def fake_urlopen(req, timeout):
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _Response()

        with patch("ai.transports.openai_compatible.urllib.request.urlopen", side_effect=fake_urlopen):
            transport.generate(AIRequest(ConversationKey("personal", "p"), None, "问题", purpose="reply"))
        system = captured["body"]["messages"][0]["content"]
        self.assertIn("语气温和、专业、自然", system)
        self.assertIn("不使用 Markdown", system)

    def test_network_timeout_has_an_explicit_retryable_error(self):
        definition = ModelDefinition("fake", "fake", "model", "https://example.invalid/chat", api_key="secret")
        transport = OpenAICompatibleTransport(definition, PromptBuilder())
        request = AIRequest(ConversationKey("personal", "p"), None, "问题")
        with patch("ai.transports.openai_compatible.urllib.request.urlopen", side_effect=TimeoutError("timeout")):
            with self.assertRaises(AIError) as raised:
                transport.generate(request)
        self.assertEqual(raised.exception.code, "provider_timeout")
        self.assertTrue(raised.exception.retryable)


if __name__ == "__main__":
    unittest.main()
