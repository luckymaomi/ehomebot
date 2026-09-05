import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from app.presentation.banner import render_banner
from app.presentation.console import ConsolePresenter
from core.contracts import ConversationKey, DeliveryResult, MessageEvent


class PresentationTests(unittest.TestCase):
    def test_banner_has_bold_ehomebot_wordmark_and_brand_title(self):
        banner = render_banner(ansi=False)
        self.assertIn("EhomeBot", banner)
        self.assertGreaterEqual(len(banner.splitlines()), 6)

    def test_console_projects_receive_operator_reply_and_ack_events(self):
        output = []
        presenter = ConsolePresenter(output=output.append)
        key = ConversationKey("personal", "p")
        presenter.message(MessageEvent("in", key, "u", "inbound", "remote", sender_name="刘玉琨", text="你好"))
        presenter.message(MessageEvent("command", key, "bot", "outbound", "operator", text="/help"))
        presenter.message(MessageEvent("countdown", key, "bot", "outbound", "operator", text="倒数日"))
        presenter.activity("processing_started", message=MessageEvent("countdown", key, "bot", "outbound", "operator"), route="countdown_day")
        presenter.activity("reply_generated", message=MessageEvent("source", key, "u", "inbound", "remote"), reply="回复", route="ai", chunk_count=1)
        presenter.activity("delivery_settled", result=DeliveryResult("sent", "d", "remote-id"))
        text = "\n".join(output)
        self.assertIn("[收到消息]", text)
        self.assertIn("[本人命令]", text)
        self.assertIn("[正在处理] p | 倒数日", text)
        self.assertIn("[生成回复]", text)
        self.assertIn("[发送成功] ACK result:0", text)


if __name__ == "__main__":
    unittest.main()
