import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.contracts import AgentMessage, ProviderRequest, SystemLayers, ToolCall
from ai.models.catalog import ModelDefinition
from ai.prompt.assembly import block
from ai.transports.openai_compatible import OpenAICompatibleAdapter
from core.errors import AIError


class _Response:
    def __init__(self, payload=None):
        self.payload = payload or {"model": "model", "choices": [{"message": {"content": "完成"}}]}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


def _definition(endpoint="https://example.invalid/v1/chat/completions"):
    return ModelDefinition("fake", "fake", "model", endpoint, api_key="secret")


class TransportTests(unittest.TestCase):
    def test_health_check_uses_authenticated_models_get_without_completion_body(self):
        adapter = OpenAICompatibleAdapter(_definition())
        captured = {}

        def fake_urlopen(request, timeout):
            captured.update(method=request.method, url=request.full_url, authorization=request.get_header("Authorization"), data=request.data, timeout=timeout)
            return _Response()

        with patch("ai.transports.openai_compatible.urllib.request.urlopen", side_effect=fake_urlopen):
            adapter.health_check(timeout=0.25)
        self.assertEqual(captured, {
            "method": "GET",
            "url": "https://example.invalid/v1/models",
            "authorization": "Bearer secret",
            "data": None,
            "timeout": 0.25,
        })

    def test_request_renders_layers_into_one_system_message_with_canonical_replay_and_tools(self):
        adapter = OpenAICompatibleAdapter(_definition("https://example.invalid/chat"))
        request = ProviderRequest(
            "model",
            SystemLayers(
                (block("规则", "规则"),),
                (block("人格", "人格"),),
                (block("事实", "事实"),),
                (block("技能", "技能"),),
            ),
            (
                AgentMessage("user", "请总结"),
                AgentMessage("assistant", tool_calls=(ToolCall("c1", "history_query", "{}"),), reasoning_content="推理"),
                AgentMessage("tool", '{"count":1}', tool_call_id="c1", tool_name="history_query"),
            ),
            ({"type": "function", "function": {"name": "history_query", "parameters": {"type": "object"}}},),
            1024,
        )
        captured = {}

        def fake_urlopen(wire_request, timeout):
            captured["body"] = json.loads(wire_request.data.decode("utf-8"))
            return _Response()

        with patch("ai.transports.openai_compatible.urllib.request.urlopen", side_effect=fake_urlopen):
            result = adapter.complete(request)

        self.assertEqual(result.content, "完成")
        body = captured["body"]
        self.assertEqual([item["role"] for item in body["messages"]], ["system", "user", "assistant", "tool"])
        system = body["messages"][0]["content"]
        self.assertIn("[Static operating layer]\n[规则]\n规则", system)
        self.assertIn("[Persona layer]\n[人格]\n人格", system)
        self.assertIn("[Runtime facts layer]\n[事实]\n事实", system)
        self.assertIn("[Skills layer]\n[技能]\n技能", system)
        self.assertEqual(body["messages"][-1]["tool_call_id"], "c1")
        self.assertEqual(body["tools"][0]["function"]["name"], "history_query")
        self.assertEqual(body["tool_choice"], "auto")
        self.assertEqual(body["max_tokens"], 1024)

    def test_response_preserves_reasoning_and_provider_metadata(self):
        payload = {
            "model": "returned-model",
            "usage": {"prompt_tokens": 12},
            "choices": [{"message": {
                "role": "assistant",
                "content": None,
                "reasoning_content": "内部推理",
                "reasoning_details": [{"type": "text", "text": "detail"}],
                "tool_calls": [{
                    "id": "c1",
                    "type": "function",
                    "index": 0,
                    "function": {"name": "read", "arguments": {"path": "a.txt"}},
                }],
            }}],
        }
        adapter = OpenAICompatibleAdapter(_definition())
        request = ProviderRequest("model", SystemLayers(), (AgentMessage("user", "读取"),), (), 100)
        with patch("ai.transports.openai_compatible.urllib.request.urlopen", return_value=_Response(payload)):
            response = adapter.complete(request)
        self.assertEqual(response.reasoning_content, "内部推理")
        self.assertIn("reasoning_details", response.provider_metadata)
        self.assertEqual(response.tool_calls[0].provider_metadata, {"index": 0})
        self.assertEqual(response.tool_calls[0].arguments, '{"path":"a.txt"}')

    def test_network_timeout_has_an_explicit_retryable_error(self):
        adapter = OpenAICompatibleAdapter(_definition())
        request = ProviderRequest("model", SystemLayers(), (AgentMessage("user", "问题"),), (), 100)
        with patch("ai.transports.openai_compatible.urllib.request.urlopen", side_effect=TimeoutError("timeout")):
            with self.assertRaises(AIError) as raised:
                adapter.complete(request)
        self.assertEqual(raised.exception.code, "provider_timeout")
        self.assertTrue(raised.exception.retryable)


if __name__ == "__main__":
    unittest.main()
