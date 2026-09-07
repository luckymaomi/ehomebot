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

    def test_console_projects_history_progress_result_and_model_elapsed_time(self):
        output = []
        presenter = ConsolePresenter(output=output.append)
        key = ConversationKey("personal", "p")
        presenter.publish(RuntimeEvent("model_wait_finished", conversation=key, ok=True, data={"elapsed_seconds": 3.14}))
        presenter.publish(RuntimeEvent(
            "history_page_read",
            conversation=key,
            tool_name="history_query",
            data={
                "page": 2,
                "page_records": 99,
                "collected_records": 199,
                "earliest": "2026-03-20 09:45:49",
                "latest": "2026-07-20 12:00:00",
            },
        ))
        presenter.publish(RuntimeEvent(
            "tool_finished",
            conversation=key,
            tool_name="history_query",
            data={
                "history": {
                    "records": 798,
                    "earliest": "2026-03-20 09:45:49",
                    "latest": "2026-09-07 18:49:09",
                    "server_end": True,
                    "missing_details": 0,
                },
            },
        ))
        presenter.startup_checked(True)
        presenter.startup_checked(False)

        text = "\n".join(output)
        self.assertIn("[模型] p | 已返回 | 耗时：3.1秒", text)
        self.assertIn("[历史查询] p | 第 2 页 | 本页 99 条 | 累计 199 条", text)
        self.assertIn("[工具完成] p | 历史查询 | 798 条 | 2026-03-20 09:45:49 至 2026-09-07 18:49:09 | 服务端已结束", text)
        self.assertIn("所有功能均正常，可以开始使用。", text)
        self.assertIn("AI 功能暂不可用，其他功能均正常，可以开始使用。", text)


if __name__ == "__main__":
    unittest.main()
