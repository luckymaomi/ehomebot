import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.tools.general import definitions as general_definitions
from ai.tools.registry import ToolDefinition, ToolRegistry
from ai.tools.web import definitions as web_definitions
from core.contracts import ConversationKey


KEY = ConversationKey("personal", "p")


class ToolTests(unittest.TestCase):
    def test_registry_rejects_invalid_schema_and_arguments(self):
        with self.assertRaisesRegex(ValueError, "invalid schema"):
            ToolRegistry((ToolDefinition("bad", "bad", {"type": "missing"}, lambda _a, _c: ""),))
        registry = ToolRegistry((ToolDefinition(
            "count",
            "count",
            {
                "type": "object",
                "properties": {"value": {"type": "integer", "minimum": 1}},
                "required": ["value"],
                "additionalProperties": False,
            },
            lambda arguments, _context: str(arguments["value"]),
            read_only=True,
        ),))
        with self.assertRaisesRegex(ValueError, "invalid arguments"):
            registry.execute("count", '{"value":0}', conversation=KEY)

    def test_read_returns_a_bounded_utf8_line_range(self):
        registry = ToolRegistry(general_definitions())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "说明.txt"
            path.write_text("第一行\n第二行\n第三行\n", encoding="utf-8")
            result = registry.execute(
                "read",
                json.dumps({"path": "说明.txt", "offset": 1, "limit": 1}, ensure_ascii=False),
                conversation=KEY,
                defaults={"cwd": directory},
            )
        payload = json.loads(result.content)
        self.assertEqual(payload["content"], "2: 第二行")
        self.assertTrue(payload["has_more"])

    def test_bash_runs_powershell_in_the_explicit_working_directory(self):
        registry = ToolRegistry(general_definitions())
        with tempfile.TemporaryDirectory() as directory:
            result = registry.execute(
                "bash",
                json.dumps({"command": "Write-Output '你好'", "cwd": directory}, ensure_ascii=False),
                conversation=KEY,
            )
        payload = json.loads(result.content)
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["stdout"].strip(), "你好")
        self.assertEqual(payload["stderr"], "")

    def test_bash_timeout_is_explicit(self):
        registry = ToolRegistry(general_definitions())
        with tempfile.TemporaryDirectory() as directory:
            arguments = json.dumps({
                "command": "[Threading.Thread]::Sleep(1000)",
                "cwd": directory,
                "timeout_seconds": 0.1,
            })
            with self.assertRaisesRegex(TimeoutError, "超过"):
                registry.execute("bash", arguments, conversation=KEY)

    def test_general_tool_descriptions_leave_tool_order_to_the_model(self):
        descriptions = {item.name: item.description for item in general_definitions()}
        self.assertIn("可用于搜索、检查或执行当前任务需要的命令", descriptions["bash"])
        self.assertIn("适合读取模型已经定位", descriptions["read"])
        self.assertNotIn("先", descriptions["bash"])
        self.assertNotIn("再", descriptions["read"])

    def test_web_read_allows_a_loopback_http_page(self):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = '<html><head><title>本机页</title><style>hidden</style></head><body><p>真实正文</p></body></html>'.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        registry = ToolRegistry(web_definitions())

        result = registry.execute(
            "web_read",
            json.dumps({"url": f"http://127.0.0.1:{server.server_port}/page"}),
            conversation=KEY,
        )

        payload = json.loads(result.content)
        self.assertEqual(payload["title"], "本机页")
        self.assertIn("真实正文", payload["content"])
        self.assertNotIn("hidden", payload["content"])

    def test_web_search_parses_bing_rss_results(self):
        xml = b'<?xml version="1.0"?><rss><channel><item><title>Title</title><link>https://example.com/</link><description>Useful result</description></item></channel></rss>'

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _limit):
                return xml

        registry = ToolRegistry(web_definitions())
        with patch("ai.tools.web.urllib.request.urlopen", return_value=Response()):
            result = registry.execute(
                "web_search",
                json.dumps({"query": "test", "count": 1}),
                conversation=KEY,
            )
        payload = json.loads(result.content)
        self.assertEqual(payload["items"], [{
            "title": "Title",
            "url": "https://example.com/",
            "snippet": "Useful result",
        }])


if __name__ == "__main__":
    unittest.main()
