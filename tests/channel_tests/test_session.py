import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from channels.eim.errors import EimSendError, EimSessionError
from channels.eim.adapters import adapter_for_client_version
from channels.eim.send import (
    AckEvidence,
    ClientLogAckVerifier,
    NativeMessageFactory,
    NativeRouteState,
    NativeSendSpec,
    _message_id_state,
)
from channels.eim.session import EimSession
from core.contracts import ConversationKey


class FakeExports:
    def __init__(self, script):
        self.script = script
        self.enqueued = []
        self.released = []

    def enqueue(self, payload):
        self.enqueued.append(payload)
        self.script.emit({
            "event": "send_dispatched",
            "request_id": payload["requestId"],
            "message_id": payload["messageId"],
            "thread_id": 77,
        })
        return "queued"

    def release(self, request_id):
        self.released.append(request_id)
        return "released"

    def stop(self):
        return "stopped"


class FakeScript:
    def __init__(self, source):
        self.source = source
        self.callbacks = {}
        self.exports_sync = FakeExports(self)
        self.load_count = 0
        self.unload_count = 0

    def on(self, event, callback):
        self.callbacks[event] = callback

    def load(self):
        self.load_count += 1
        self.emit({"event": "listener_ready"})
        self.emit({"event": "transport_ready"})
        self.emit({"event": "dispatch_context_ready", "thread_id": 77})

    def unload(self):
        self.unload_count += 1

    def emit(self, payload):
        self.callbacks["message"]({"type": "send", "payload": payload}, None)


class FakeFridaSession:
    def __init__(self):
        self.callbacks = {}
        self.script = None
        self.detach_count = 0

    def on(self, event, callback):
        self.callbacks[event] = callback

    def create_script(self, source):
        self.script = FakeScript(source)
        return self.script

    def detach(self):
        self.detach_count += 1

    def terminate(self, reason="process-terminated"):
        self.callbacks["detached"](reason, None)


class FakeDevice:
    def __init__(self, pid=123):
        self.pid = pid
        self.session = FakeFridaSession()
        self.attach_count = 0

    def enumerate_processes(self):
        return [SimpleNamespace(pid=self.pid, name="eIM.exe")]

    def attach(self, pid):
        self.attach_count += 1
        if pid != self.pid:
            raise RuntimeError("wrong pid")
        return self.session


class FakeMessageFactory:
    def __init__(self):
        self.count = 0
        self.observed = []

    def observe_message_id(self, message_id):
        self.observed.append(str(message_id))

    def build(self, conversation, text, request_id):
        self.count += 1
        message_id = str(1000 + self.count)
        return NativeSendSpec(
            request_id,
            message_id,
            "刘玉琨",
            {
                "requestId": request_id,
                "messageId": message_id,
                "expectedKind": conversation.conversation_type,
                "jsonHex": text.encode("utf-8").hex(),
            },
        )


class FakeAckVerifier:
    def __init__(self):
        self.armed = []

    def arm(self):
        cursor = len(self.armed)
        self.armed.append(cursor)
        return cursor

    def verify(self, cursor, message_id, timeout, *, cancelled=None):
        return AckEvidence(message_id, 1, 1, 0)


class EimSessionTests(unittest.TestCase):
    def build_session(self):
        device = FakeDevice()
        session = EimSession(
            123,
            client_version="8.16.020",
            client_sha256="950092e1407b4feb76deb7c238fded2f13d48c94c697cb9790e97ab533e9ded7",
            protocol_user_id="900",
            device_factory=lambda: device,
            native_source="listener\nruntime",
            message_factory=FakeMessageFactory(),
            ack_verifier=FakeAckVerifier(),
        )
        return session, device

    def test_client_versions_select_independent_dispatch_adapters(self):
        old = adapter_for_client_version(
            "8.16.020",
            "950092e1407b4feb76deb7c238fded2f13d48c94c697cb9790e97ab533e9ded7",
        )
        current = adapter_for_client_version(
            "8.17.010",
            "55c7c4d80f6d0d84e4c38d4c646c8174f19235302f27996fbc8ae2d7a2300eb5",
        )

        self.assertIsNotNone(old)
        self.assertIsNotNone(current)
        self.assertEqual(old.dispatcher_offset, 0x332540)
        self.assertEqual(old.dispatch_boundary, "thunk_return")
        self.assertEqual(current.dispatcher_offset, 0x359970)
        self.assertEqual(current.dispatch_boundary, "dispatcher_return")
        self.assertNotEqual(old.runtime_config(), current.runtime_config())
        self.assertIsNone(adapter_for_client_version("8.17.010", "0" * 64))

        old_source = EimSession(
            123,
            client_version="8.16.020",
            client_sha256="950092e1407b4feb76deb7c238fded2f13d48c94c697cb9790e97ab533e9ded7",
            protocol_user_id="900",
        )._source()
        self.assertIn('"dispatcher_offset":3351872', old_source)
        self.assertIn('"dispatch_thunk_offset":3209018', old_source)
        self.assertIn('"dispatch_boundary":"thunk_return"', old_source)

    def test_session_renders_selected_runtime_adapter(self):
        session = EimSession(
            123,
            client_version="8.17.010",
            client_sha256="55c7c4d80f6d0d84e4c38d4c646c8174f19235302f27996fbc8ae2d7a2300eb5",
            protocol_user_id="900",
        )
        source = session._source()

        self.assertIn('"client_version":"8.17.010"', source)
        self.assertIn('"dispatcher_offset":3512688', source)
        self.assertIn('"dispatch_thunk_offset":null', source)
        self.assertIn('"dispatch_boundary":"dispatcher_return"', source)
        self.assertNotIn("__EIM_VERSION_ADAPTER__", source)

    def test_unknown_client_version_is_rejected_before_attach(self):
        with self.assertRaisesRegex(ValueError, "8.18.000"):
            EimSession(
                123,
                client_version="8.18.000",
                client_sha256="unknown",
                protocol_user_id="900",
            )

    def test_known_version_with_unverified_binary_is_rejected_before_attach(self):
        with self.assertRaisesRegex(ValueError, "8.17.010"):
            EimSession(
                123,
                client_version="8.17.010",
                client_sha256="0" * 64,
                protocol_user_id="900",
            )

    def test_one_attach_and_load_serves_multiple_precise_sends(self):
        session, device = self.build_session()
        events = []
        session.subscribe(events.append)
        session.start()

        first = session.send(ConversationKey("personal", "p"), "一")
        second = session.send(ConversationKey("personal", "p"), "二")

        self.assertEqual((first.message_id, second.message_id), ("1001", "1002"))
        self.assertEqual((device.attach_count, device.session.script.load_count), (1, 1))
        self.assertEqual(session.attach_count, 1)
        self.assertEqual(session.load_count, 1)
        self.assertEqual(len(device.session.script.exports_sync.enqueued), 2)
        self.assertEqual(len(device.session.script.exports_sync.released), 2)
        self.assertEqual(sum(event.get("event") == "session_ready" for event in events), 1)
        session.close()
        session.close()
        self.assertEqual((device.session.script.unload_count, device.session.detach_count), (1, 1))

    def test_concurrent_callers_keep_distinct_request_and_message_ids(self):
        session, device = self.build_session()
        session.start()
        receipts = []

        def send(index):
            receipts.append(session.send(ConversationKey("personal", "p"), str(index)))

        threads = [threading.Thread(target=send, args=(index,)) for index in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(2)

        payloads = device.session.script.exports_sync.enqueued
        self.assertEqual({receipt.message_id for receipt in receipts}, {"1001", "1002"})
        self.assertEqual(len({payload["requestId"] for payload in payloads}), 2)
        self.assertEqual(len({payload["messageId"] for payload in payloads}), 2)
        session.close()

    def test_detach_sets_one_terminal_reason_and_rejects_new_send(self):
        session, device = self.build_session()
        events = []
        session.subscribe(events.append)
        session.start()
        device.session.terminate()
        device.session.terminate("connection-terminated")

        self.assertFalse(session.online())
        self.assertFalse(session.ready())
        self.assertIn("process-terminated", session.stop_reason)
        self.assertEqual(sum(event.get("event") == "session_stopped" for event in events), 1)
        with self.assertRaises(EimSessionError):
            session.send(ConversationKey("personal", "p"), "正文")

    def test_mobile_sync_does_not_advance_desktop_message_id(self):
        session, device = self.build_session()
        published_after_observe = []
        session.subscribe(
            lambda payload: published_after_observe.append(
                (payload.get("event"), tuple(session.message_factory.observed))
            )
        )
        session.start()
        device.session.script.emit({
            "event": "message_notice",
            "session_type": 3,
            "sender_id": "900",
            "receiver_id": "900",
            "sender_role_id": "900",
            "message_id": "2001",
        })

        notice = next(item for item in published_after_observe if item[0] == "message_notice")
        self.assertEqual(notice[1], ())
        session.close()

    def test_unverified_mobile_sync_does_not_advance_message_id(self):
        session, device = self.build_session()
        session.start()
        device.session.script.emit({
            "event": "message_notice",
            "session_type": 4,
            "sender_id": "900",
            "receiver_id": "different-account",
            "sender_role_id": "900",
            "message_id": "2002",
        })

        self.assertEqual(session.message_factory.observed, [])
        session.close()


class NativeSendTests(unittest.TestCase):
    def test_snapshot_recovers_desktop_sequence_with_more_mobile_sync_records(self):
        with sqlite3.connect(":memory:") as database:
            database.row_factory = sqlite3.Row
            database.execute(
                "CREATE TABLE t_msg_records(msgid_ TEXT,msgTime INTEGER,"
                "senderRoleType INTEGER,senderRoleID INTEGER,senderID INTEGER,msgSendType INTEGER)"
            )
            desktop_ids = [((100 + second) << 8) | second for second in (8, 9, 10)]
            mobile_ids = [((10000 + second) << 8) | second for second in range(5, 11)]
            database.executemany(
                "INSERT INTO t_msg_records VALUES(?,?,?,?,?,?)",
                [(str(identifier), second, 0, 8, 8, 0) for identifier, second in zip(desktop_ids, (8, 9, 10))]
                + [(str(identifier), second, 0, 8, 8, 1) for identifier, second in zip(mobile_ids, range(5, 11))],
            )
            state = _message_id_state(database, 8)

        self.assertEqual(state["epoch"], 100)
        self.assertEqual(state["latest_message_id"], desktop_ids[-1])
        self.assertEqual(state["latest_send_time"], 10)
        self.assertEqual(state["existing_message_ids"], frozenset(desktop_ids + mobile_ids))
        route = NativeRouteState(target_name="测试会话", current_user_id=8,
                                 recipient_id=9, session_id="9", **state)
        factory = NativeMessageFactory(route_loader=lambda _key: route, clock=lambda: 10)
        first = factory.build(ConversationKey("personal", "9"), "第一条回复", "first")
        second = factory.build(ConversationKey("personal", "9"), "第二条回复", "second")
        self.assertEqual(int(first.message_id), desktop_ids[-1] + 1)
        self.assertEqual(int(second.message_id), desktop_ids[-1] + 2)

    @staticmethod
    def route(name="刘玉琨"):
        return NativeRouteState(
            target_name=name,
            current_user_id=8,
            sender_role_type=0,
            sender_role_id=8,
            epoch=100,
            latest_message_id=1000,
            latest_send_time=3,
            recipient_id=9,
            session_id="9",
            existing_message_ids=frozenset({1000}),
        )

    def test_message_factory_supports_allowlisted_routes_and_monotonic_ids(self):
        route = self.route()
        factory = NativeMessageFactory(route_loader=lambda _conversation: route, clock=lambda: 10.0)
        key = ConversationKey("personal", "9")

        first = factory.build(key, "正文一", "request-1")
        second = factory.build(key, "正文二", "request-2")

        self.assertGreater(int(second.message_id), int(first.message_id))
        self.assertEqual(int(second.message_id) & 0xFF, ((int(first.message_id) & 0xFF) + 1) & 0xFF)
        self.assertEqual(first.script_payload["expectedKind"], "personal")
        self.assertNotIn("正文一", str(first.script_payload))
        observed_id = str(int(second.message_id) + 5)
        factory.observe_message_id(observed_id)
        after_observed = factory.build(key, "正文三", "request-3")
        self.assertGreater(int(after_observed.message_id), int(observed_id))
        other = NativeMessageFactory(
            route_loader=lambda _conversation: self.route("其他白名单联系人"),
            clock=lambda: 10.0,
        ).build(key, "正文", "request-4")
        self.assertTrue(other.message_id)

    def test_mobile_device_id_cannot_block_desktop_sequence_forever(self):
        factory = NativeMessageFactory(route_loader=lambda _conversation: self.route(), clock=lambda: 10.0)
        factory.observe_message_id("2400000000000000000")
        with self.assertRaisesRegex(EimSendError, "没有可用值"):
            factory.build(ConversationKey("personal", "9"), "正文", "request-mobile")

    def test_log_verifier_requires_one_builder_and_one_success_ack(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "eim.log"
            log.write_bytes(b"")
            verifier = ClientLogAckVerifier(log_path=log, poll_seconds=0.001, settle_seconds=0)
            cursor = verifier.arm()
            log.write_text(
                "buildSendMsgReq msgID: 123\nSendMsgAck msgID: 123, result: 0\n",
                encoding="gb18030",
            )
            evidence = verifier.verify(cursor, "123", 0.1)
            self.assertEqual((evidence.builder_count, evidence.ack_count, evidence.ack_result), (1, 1, 0))

            cursor = verifier.arm()
            with log.open("a", encoding="gb18030") as stream:
                stream.write(
                    "buildSendMsgReq msgID: 456\n"
                    "SendMsgAck msgID: 456, result: 0\n"
                    "SendMsgAck msgID: 456, result: 0\n"
                )
            with self.assertRaisesRegex(EimSendError, "唯一"):
                verifier.verify(cursor, "456", 0.1)


if __name__ == "__main__":
    unittest.main()
