import json
import sys
import unittest
import urllib.parse
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.contracts import AgentMessage, ProviderRequest, SystemLayers
from ai.models.catalog import ModelDefinition
from ai.prompt.assembly import block
from ai.providers.xfai import XfaiProvider
from app.config.models import parse_models
from core.errors import AIError


class Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


def _provider():
    return XfaiProvider(ModelDefinition("xfai", "xfai", "Spark LITE", "https://example.invalid/xfai/"))


class XfaiProviderTests(unittest.TestCase):
    def test_default_model_is_xfai_without_an_api_key(self):
        catalog = parse_models({})
        self.assertEqual(catalog.active_model, "xfai")
        self.assertEqual(catalog.get().api_key, "")

    def test_complete_projects_system_transcript_and_tools_into_message_parameter(self):
        request = ProviderRequest(
            "Spark LITE",
            SystemLayers(static_rules=(block("规则", "只依据证据"),)),
            (
                AgentMessage("user", "第一句"),
                AgentMessage("assistant", "已经处理"),
                AgentMessage("tool", "可用证据", tool_call_id="tool-1", tool_name="查询"),
                AgentMessage("user", "请给结论"),
            ),
            ({"type": "function", "function": {"name": "lookup"}},),
            512,
        )
        captured = {}

        def fake_urlopen(wire_request, timeout):
            captured["url"] = wire_request.full_url
            captured["timeout"] = timeout
            return Response({"code": 200, "data": {"model": "Spark LITE", "answer": "结论", "total_tokens": "12"}})

        with patch("ai.providers.xfai.urllib.request.urlopen", side_effect=fake_urlopen):
            result = _provider().complete(request, timeout=0.25)

        message = urllib.parse.parse_qs(urllib.parse.urlsplit(captured["url"]).query)["message"][0]
        self.assertIn("[系统指令]", message)
        self.assertIn("只依据证据", message)
        self.assertIn("[运行时能力]", message)
        self.assertIn("[用户]\n第一句", message)
        self.assertIn("[助手]\n已经处理", message)
        self.assertIn("[工具结果：查询]\n可用证据", message)
        self.assertIn("[用户]\n请给结论", message)
        self.assertEqual(captured["timeout"], 0.25)
        self.assertEqual(result.content, "结论")
        self.assertEqual(result.usage, {"total_tokens": 12})

    def test_health_check_accepts_the_documented_missing_message_response(self):
        with patch(
            "ai.providers.xfai.urllib.request.urlopen",
            return_value=Response({"code": 203, "msg": "请输入待处理的消息内容"}),
        ) as urlopen:
            _provider().health_check(timeout=0.5)

        self.assertEqual(urlopen.call_args.args[0].full_url, "https://example.invalid/xfai/")

    def test_health_check_rejects_any_other_application_response(self):
        with patch(
            "ai.providers.xfai.urllib.request.urlopen",
            return_value=Response({"code": 200, "data": {}}),
        ):
            with self.assertRaisesRegex(AIError, "健康检查响应异常"):
                _provider().health_check()

    def test_complete_requires_a_user_message(self):
        request = ProviderRequest("Spark LITE", SystemLayers(), (AgentMessage("assistant", "已有回复"),), (), 512)
        with self.assertRaisesRegex(AIError, "缺少用户消息"):
            _provider().complete(request)

    def test_request_too_large_is_mapped_to_a_friendly_error(self):
        request = ProviderRequest("Spark LITE", SystemLayers(), (AgentMessage("user", "内容"),), (), 512)
        error = urllib.error.HTTPError("https://example.invalid/xfai/", 414, "URI Too Long", {}, None)
        with patch("ai.providers.xfai.urllib.request.urlopen", side_effect=error):
            with self.assertRaises(AIError) as raised:
                _provider().complete(request)

        self.assertEqual(raised.exception.code, "provider_request_too_large")
        self.assertEqual(str(raised.exception), "当前上下文过长，AI服务暂时不可用")


if __name__ == "__main__":
    unittest.main()
