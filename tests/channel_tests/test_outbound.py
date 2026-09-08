import sys
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from channels.eim.errors import EimSendError
from channels.eim.stream import EimMessageSource
from channels.outbound.correlation import OutboundCorrelation
from channels.outbound.mapping import message_from_sendmsg
from channels.outbound.sender import EimOutboundSender
from core.contracts import AckReceipt, ConversationKey, DeliveryEnvelope


class FakeSession:
    def __init__(self):
        self.callback = None
        self.requests = []
        self.is_online = True
        self.is_ready = True

    def subscribe(self, callback):
        self.callback = callback

    def unsubscribe(self, callback):
        if self.callback == callback:
            self.callback = None

    def publish(self, payload):
        if self.callback:
            self.callback(payload)

    def online(self):
        return self.is_online

    def ready(self):
        return self.is_ready

    def send(self, conversation, text):
        self.requests.append((conversation, text))
        return AckReceipt("remote-1", 1, 1, 0, 0.02)


class OutboundAdapterTests(unittest.TestCase):
    def test_outbound_correlation_covers_native_dispatch_wait_and_expires(self):
        now = [0.0]
        key = ConversationKey("personal", "p")
        request = DeliveryEnvelope("delivery", key, "较长的自动回复")
        correlation = OutboundCorrelation(clock=lambda: now[0])
        correlation.register(request)
        correlation.register(request)
        now[0] = 31.0
        self.assertEqual(correlation.consume(key, request.text), "delivery")
        self.assertIsNone(correlation.consume(key, request.text))

        correlation.register(request)
        correlation.discard(request)
        self.assertIsNone(correlation.consume(key, request.text))

        correlation.register(request)
        now[0] = 332.0
        self.assertIsNone(correlation.consume(key, request.text))

    def test_sendmsg_maps_personal_and_group_operator_events(self):
        personal = message_from_sendmsg(
            {"session_type": 0, "receiver_id": "p", "sender_id": "bot", "message_id": "m1", "text": "/help"},
            origin="operator",
        )
        group = message_from_sendmsg(
            {"session_type": 1, "session_id": "g", "sender_id": "bot", "message_id": "m2", "text": "总结 3天"},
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
        correlation.register(DeliveryEnvelope("delivery", key, "自动回复"))
        handled = []
        session = FakeSession()
        source = EimMessageSource(
            session,
            protocol_user_id="bot",
            correlation=correlation,
        )
        source.subscribe(handled.append)
        payloads = (
            {"event": "outbound_message", "session_type": 0, "receiver_id": "p", "sender_id": "bot", "message_id": "manual", "text": "/help"},
            {"event": "outbound_message", "session_type": 0, "receiver_id": "p", "sender_id": "bot", "message_id": "auto", "text": "自动回复"},
        )
        for payload in payloads:
            session.publish(payload)
        source.close()
        self.assertEqual([(message.message_id, message.origin) for message in handled], [("manual", "operator")])

    def test_stream_dispatches_verified_mobile_sync_as_operator(self):
        handled = []
        session = FakeSession()
        source = EimMessageSource(
            session,
            protocol_user_id="900",
        )
        source.subscribe(handled.append)
        session.publish({
            "event": "message_notice",
            "session_type": 4,
            "session_id": "g",
            "sender_id": "900",
            "receiver_id": "900",
            "sender_role_id": "900",
            "receiver_role_id": "member-role",
            "message_id": "mobile-group",
            "text": "/help",
        })
        source.close()

        self.assertEqual([(message.message_id, message.origin) for message in handled], [("mobile-group", "operator")])

    def test_stream_dispatches_desktop_owner_recall_as_operator(self):
        handled = []
        session = FakeSession()
        source = EimMessageSource(session, protocol_user_id="900")
        source.subscribe(handled.append)
        session.publish({
            "event": "outbound_message",
            "session_type": 1,
            "session_id": "g",
            "sender_id": "900",
            "message_id": "desktop-recall",
            "message_type": 50,
        })
        source.close()

        self.assertEqual(
            [(message.message_id, message.origin, message.message_type) for message in handled],
            [("desktop-recall", "operator", "50")],
        )

    def test_stream_completes_sender_name_from_directory_snapshot(self):
        handled = []
        session = FakeSession()
        source = EimMessageSource(
            session,
            protocol_user_id="900",
            bot_name="机器人",
            employees={"u1": "通讯录姓名", "900": "当前账号"},
            member_names={"g": {"u2": "群昵称"}},
        )
        source.subscribe(handled.append)
        session.publish({
            "event": "message_notice", "session_type": 0, "sender_id": "u1",
            "message_id": "personal-name", "text": "你好",
        })
        session.publish({
            "event": "message_notice", "session_type": 1, "session_id": "g", "sender_id": "u2",
            "message_id": "group-name", "text": "群消息",
        })
        session.publish({
            "event": "outbound_message", "session_type": 0, "receiver_id": "u1", "sender_id": "900",
            "message_id": "operator-name", "text": "/help",
        })
        source.close()
        names = {message.message_id: message.actor.display_name for message in handled}
        self.assertEqual(names, {"personal-name": "通讯录姓名", "group-name": "群昵称", "operator-name": "机器人"})

    def test_realtime_hot_path_never_opens_database_and_unknown_name_does_not_block(self):
        handled = []
        session = FakeSession()
        source = EimMessageSource(session, protocol_user_id="900")
        source.subscribe(handled.append)

        with patch("history.eim.snapshot.connect_snapshot") as connector:
            session.publish({
                "event": "message_notice",
                "session_type": 0,
                "sender_id": "unknown-user",
                "message_id": "hot-path",
                "text": "你好",
            })
            source.close()

        connector.assert_not_called()
        self.assertEqual([message.message_id for message in handled], ["hot-path"])
        self.assertEqual(handled[0].actor.display_name, "")

    def test_sender_uses_resident_session_and_preserves_ack_identity(self):
        session = FakeSession()
        correlation = OutboundCorrelation()
        key = ConversationKey("group", "g")
        request = DeliveryEnvelope("delivery", key, "正文")
        sender = EimOutboundSender(session, correlation=correlation)

        result = sender.send(request)

        self.assertEqual((result.status, result.remote_message_id), ("sent", "remote-1"))
        self.assertEqual(session.requests, [(key, "正文")])
        self.assertEqual(correlation.consume(key, "正文"), "delivery")

    def test_sender_discards_correlation_after_native_failure(self):
        class FailedSession(FakeSession):
            def send(self, conversation, text):
                raise EimSendError("ACK 不唯一", retryable=False)

        correlation = OutboundCorrelation()
        key = ConversationKey("personal", "p")
        request = DeliveryEnvelope("delivery", key, "正文")
        result = EimOutboundSender(FailedSession(), correlation=correlation).send(request)

        self.assertEqual((result.status, result.retryable), ("failed", False))
        self.assertIn("ACK 不唯一", result.error)
        self.assertIsNone(correlation.consume(key, "正文"))


if __name__ == "__main__":
    unittest.main()
