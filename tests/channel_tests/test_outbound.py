import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from channels.eim.stream import EimMessageSource
from channels.outbound.correlation import OutboundCorrelation
from channels.outbound.mapping import message_from_sendmsg
from channels.outbound.sender import EimOutboundSender
from core.contracts import ConversationKey, ReplyRequest


class OutboundAdapterTests(unittest.TestCase):
    def test_outbound_correlation_covers_native_dispatch_wait_and_expires(self):
        now = [0.0]
        key = ConversationKey("personal", "p")
        request = ReplyRequest("delivery", key, "较长的自动回复")
        correlation = OutboundCorrelation(clock=lambda: now[0])
        correlation.register(request)
        correlation.register(request)
        now[0] = 31.0
        self.assertEqual(correlation.consume(key, request.text), "delivery")
        self.assertIsNone(correlation.consume(key, request.text))

        correlation.register(request)
        now[0] = 332.0
        self.assertIsNone(correlation.consume(key, request.text))

    @patch("channels.eim.stream.subprocess.Popen")
    def test_listener_process_uses_utf8_mode(self, popen):
        process = SimpleNamespace(stdout=[], poll=lambda: 0)
        popen.return_value = process
        source = EimMessageSource(script="listener.py", python_executable="python")
        source.subscribe(lambda _message: None)
        source._thread.join(1)
        source._workers.shutdown(wait=True)
        self.assertEqual(popen.call_args.args[0], ["python", "-X", "utf8", "listener.py"])

    def test_sendmsg_maps_personal_and_group_operator_events(self):
        personal = message_from_sendmsg(
            {"session_type": 0, "receiver_id": "p", "sender_id": "bot", "message_id": "m1", "text": "/ help"},
            origin="operator",
        )
        group = message_from_sendmsg(
            {"session_type": 1, "session_id": "g", "sender_id": "bot", "message_id": "m2", "text": "/ 总结3天"},
            origin="operator",
        )
        self.assertEqual((personal.direction, personal.origin, personal.conversation), ("outbound", "operator", ConversationKey("personal", "p")))
        self.assertEqual((group.direction, group.origin, group.conversation), ("outbound", "operator", ConversationKey("group", "g")))

    def test_sendmsg_accepts_the_two_chat_session_types(self):
        with self.assertRaisesRegex(ValueError, "SENDMSG"):
            message_from_sendmsg({"session_type": 3, "message_id": "system"}, origin="operator")

    def test_stream_dispatches_operator_and_only_observes_automation(self):
        key = ConversationKey("personal", "p")
        correlation = OutboundCorrelation()
        correlation.register(ReplyRequest("delivery", key, "自动回复"))
        observed = []
        handled = []
        payloads = (
            {"event": "outbound_message", "session_type": 0, "receiver_id": "p", "sender_id": "bot", "message_id": "manual", "text": "/ help"},
            {"event": "outbound_message", "session_type": 0, "receiver_id": "p", "sender_id": "bot", "message_id": "auto", "text": "自动回复"},
        )
        source = EimMessageSource(correlation=correlation, message_observer=observed.append)
        source.handler = handled.append
        source.process = SimpleNamespace(
            stdout=[json.dumps(item, ensure_ascii=False) + "\n" for item in payloads],
            poll=lambda: 0,
        )
        source._read()
        source._workers.shutdown(wait=True)
        self.assertEqual({message.origin for message in observed}, {"operator", "automation"})
        self.assertEqual([(message.message_id, message.origin) for message in handled], [("manual", "operator")])

    def test_native_sender_requires_one_success_ack(self):
        calls = []

        def runner(command, **kwargs):
            calls.append((command, kwargs))
            return SimpleNamespace(
                returncode=0,
                stdout='{"status":"ok","ack_result_0_count":1,"message_id":"remote-1"}\n',
                stderr="",
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "send_message.py"
            script.write_text("# adapter\n", encoding="utf-8")
            correlation = OutboundCorrelation()
            key = ConversationKey("group", "g")
            sender = EimOutboundSender(repository_root=root, script=script, runner=runner, correlation=correlation)
            result = sender.send(ReplyRequest("delivery", key, "正文"))
        self.assertEqual((result.status, result.remote_message_id), ("sent", "remote-1"))
        self.assertEqual(correlation.consume(key, "正文"), "delivery")
        self.assertIn("--conversation-type", calls[0][0])
        self.assertIn("--conversation-id", calls[0][0])

    def test_native_sender_reports_timeout_as_retryable(self):
        def runner(_command, **_kwargs):
            raise subprocess.TimeoutExpired("sender", 1)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "send_message.py"
            script.write_text("# adapter\n", encoding="utf-8")
            sender = EimOutboundSender(repository_root=root, script=script, runner=runner)
            result = sender.send(ReplyRequest("delivery", ConversationKey("personal", "p"), "正文"))
        self.assertEqual(result.status, "failed")
        self.assertTrue(result.retryable)
        self.assertIn("超时", result.error)


if __name__ == "__main__":
    unittest.main()
