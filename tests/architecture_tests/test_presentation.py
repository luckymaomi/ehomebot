import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from app.presentation.banner import render_banner
from app.presentation.console import ConsolePresenter
from core.contracts import ConversationKey, RuntimeEvent
from policy.config import AllowlistEntry, PolicyConfig


class PresentationTests(unittest.TestCase):
    def test_banner_has_bold_ehomebot_wordmark_and_brand_title(self):
        banner = render_banner(ansi=False)
        self.assertIn("EhomeBot", banner)
        self.assertGreaterEqual(len(banner.splitlines()), 6)

    def test_console_projects_receive_operator_reply_and_ack_events(self):
        output = []
        presenter = ConsolePresenter(output=output.append)
        key = ConversationKey("personal", "p")
        presenter.publish(RuntimeEvent("message_received", conversation=key, message_id="in", text="你好", data={"sender_id": "u", "sender_name": "刘玉琨", "direction": "inbound", "origin": "remote", "mentioned_bot": False}))
        presenter.publish(RuntimeEvent("message_received", conversation=key, message_id="command", text="/help", data={"sender_id": "bot", "sender_name": "", "direction": "outbound", "origin": "operator", "mentioned_bot": False}))
        presenter.publish(RuntimeEvent("message_received", conversation=key, message_id="countdown", text="倒数日", data={"sender_id": "bot", "sender_name": "", "direction": "outbound", "origin": "operator", "mentioned_bot": False}))
        presenter.publish(RuntimeEvent("processing_started", conversation=key, route="countdown_day"))
        presenter.publish(RuntimeEvent("reply_generated", conversation=key, route="reply", text="回复", data={"chunk_count": 1, "reply": "回复"}))
        presenter.publish(RuntimeEvent("delivery_settled", conversation=key, state="sent", ok=True, data={"remote_message_id": "remote-id"}))
        text = "\n".join(output)
        self.assertIn("[收到消息]", text)
        self.assertIn("[本人命令]", text)
        self.assertIn("[正在处理] p | 倒数日", text)
        self.assertIn("[生成回复]", text)
        self.assertIn("[发送成功] ACK result:0", text)

    def test_console_summarizes_enabled_allowlists_on_one_line(self):
        output = []
        presenter = ConsolePresenter(output=output.append)
        presenter.allowlist_summary(PolicyConfig(
            personal_allowlist=(
                AllowlistEntry("p1", "刘玉琨", enabled=True),
                AllowlistEntry("p2", "不启用", enabled=False),
                AllowlistEntry("p3", "", enabled=True),
            ),
            group_allowlist=(
                AllowlistEntry("g1", "运行群", enabled=True),
                AllowlistEntry("g2", "值班群", enabled=True),
            ),
        ))
        self.assertEqual(output, ["[启动检查] 当前可用白名单 | 私聊：刘玉琨 p3 | 群聊：运行群 值班群"])


if __name__ == "__main__":
    unittest.main()
