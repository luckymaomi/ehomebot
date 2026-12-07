import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from core.contracts import Attachment, ConversationKey
from core.inbound_announce import build_inbound_utterance
from core.inbound_announce_filter import classify_inbound_announce
from tests.support.runtime_fakes import make_message


class InboundAnnounceFilterTests(unittest.TestCase):
    def test_plain_text_keeps_full_body(self):
        message = make_message("t1", ConversationKey("personal", "p"), "明天开会", sender="张三")
        decision = classify_inbound_announce(message)
        self.assertEqual(decision.mode, "text")
        self.assertEqual(
            build_inbound_utterance(message, decision),
            "张三说：明天开会",
        )

    def test_realtime_file_json_announces_kind_only(self):
        payload = (
            '{"type":1,"body":{"fileToken":"388037803275633083172466ei26",'
            '"fileName":"蒋仲春培训记录-训练经历导出.xlsx","fileSize":23965}}'
        )
        message = make_message(
            "f1",
            ConversationKey("personal", "500014"),
            payload,
            sender="群组管理员",
            message_type="text",
        )
        decision = classify_inbound_announce(message)
        self.assertEqual((decision.mode, decision.kind), ("kind", "file"))
        self.assertEqual(
            build_inbound_utterance(message, decision),
            "群组管理员发来文件",
        )

    def test_image_type_and_filename_blob_announces_image(self):
        typed = make_message(
            "i1",
            ConversationKey("personal", "p"),
            '{"type":"image","file_name":"a.jpg","file_token":"token"}',
            sender="李四",
            message_type="1",
        )
        blob = make_message(
            "i2",
            ConversationKey("personal", "p"),
            "9f0e1a4068f08f45813a161665f62c52.jpg9f0e13177677434527609649eim2",
            sender="李四",
        )
        for message in (typed, blob):
            decision = classify_inbound_announce(message)
            self.assertEqual((decision.mode, decision.kind), ("kind", "image"))
            self.assertEqual(
                build_inbound_utterance(message, decision),
                "李四发来图片",
            )

    def test_attachment_contract_overrides_text(self):
        message = make_message(
            "a1",
            ConversationKey("personal", "p"),
            "看起来像普通字",
            sender="王五",
            attachments=(Attachment("file", name="报告.xlsx"),),
        )
        decision = classify_inbound_announce(message)
        self.assertEqual((decision.mode, decision.kind), ("kind", "file"))
        self.assertEqual(
            build_inbound_utterance(message, decision),
            "王五发来文件",
        )

    def test_recall_is_skipped(self):
        message = make_message(
            "r1",
            ConversationKey("personal", "p"),
            "撤回了什么",
            sender="赵六",
            message_type="50",
        )
        decision = classify_inbound_announce(message)
        self.assertEqual(decision.mode, "skip")
        self.assertIsNone(build_inbound_utterance(message, decision))

    def test_current_login_sender_is_skipped(self):
        message = make_message(
            "self-1",
            ConversationKey("personal", "me"),
            "我发给自己的备注",
            sender="295494",
        )
        decision = classify_inbound_announce(message, self_user_id="295494")
        self.assertEqual((decision.mode, decision.kind), ("skip", "self"))
        self.assertIsNone(build_inbound_utterance(message, decision, self_user_id="295494"))
        other = classify_inbound_announce(message, self_user_id="999")
        self.assertEqual(other.mode, "text")

    def test_quote_and_forward_are_kind_only(self):
        quote = make_message(
            "q1",
            ConversationKey("personal", "p"),
            '{"type":"quote","reply_text":"原话","file_name":"x.jpg"}',
            sender="甲",
            message_type="61",
        )
        forward = make_message(
            "fwd",
            ConversationKey("personal", "p"),
            '{"type":"combined_forward","title":"聊天记录","summary":"很多内容"}',
            sender="乙",
            message_type="64",
        )
        self.assertEqual(
            build_inbound_utterance(quote),
            "甲发来引用消息",
        )
        self.assertEqual(
            build_inbound_utterance(forward),
            "乙发来合并转发",
        )


if __name__ == "__main__":
    unittest.main()
