from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from channels.eim.errors import EimSendError, EimSessionError
from channels.eim.adapters import adapter_for_client_version
from channels.eim.send import ClientLogAckVerifier, NativeMessageFactory
from core.contracts import AckReceipt, ConversationKey


@dataclass(slots=True)
class _PendingDispatch:
    event: threading.Event
    dispatched: bool = False
    error: str = ""
    retryable: bool = True


class EimSession:
    """Owns the only Frida attachment used by one EhomeBot process."""

    def __init__(
        self,
        pid: int,
        *,
        client_version: str,
        client_sha256: str,
        account_root: str | Path | None = None,
        protocol_user_id: object,
        device_factory: Callable[[], object] | None = None,
        native_source: str | None = None,
        message_factory=None,
        ack_verifier=None,
        dispatch_timeout: float = 60.0,
        ack_timeout: float = 30.0,
    ):
        self.pid = int(pid)
        adapter = adapter_for_client_version(client_version, client_sha256)
        if adapter is None:
            raise ValueError(f"E 家客户端二进制尚未适配：{client_version}，SHA-256 {client_sha256}")
        self.client_version = adapter.client_version
        self.version_adapter = adapter
        self.account_root = Path(account_root) if account_root else None
        self.protocol_user_id = str(protocol_user_id or "").strip()
        if not self.protocol_user_id:
            raise ValueError("E 家常驻会话必须绑定协议用户 ID")
        self.device_factory = device_factory or _local_device
        self.native_source = native_source
        self.message_factory = message_factory or NativeMessageFactory(account_root=self.account_root)
        self.ack_verifier = ack_verifier or ClientLogAckVerifier(account_root=self.account_root)
        self.dispatch_timeout = max(0.1, float(dispatch_timeout))
        self.ack_timeout = max(0.1, float(ack_timeout))

        self.attach_count = 0
        self.load_count = 0
        self._guard = threading.RLock()
        self._send_lock = threading.Lock()
        self._ready = threading.Event()
        self._terminated = threading.Event()
        self._subscribers: list[Callable[[dict[str, object]], None]] = []
        self._pending: dict[str, _PendingDispatch] = {}
        self._device = None
        self._frida_session = None
        self._script = None
        self._starting = False
        self._online = False
        self._closing = False
        self._closed = False
        self._listener_ready = False
        self._transport_ready = False
        self._dispatch_ready = False
        self._ready_published = False
        self._stopped_published = False
        self._stop_reason = ""

    @property
    def stop_reason(self) -> str:
        with self._guard:
            return self._stop_reason

    def subscribe(self, callback: Callable[[dict[str, object]], None]) -> None:
        with self._guard:
            if callback not in self._subscribers:
                self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[dict[str, object]], None]) -> None:
        with self._guard:
            self._subscribers = [item for item in self._subscribers if item != callback]

    def start(self) -> None:
        with self._guard:
            if self._closed:
                raise EimSessionError("E 家常驻会话已经关闭", retryable=False)
            if self._online or self._starting:
                return
            self._starting = True
        frida_session = None
        script = None
        try:
            device = self.device_factory()
            matches = [
                process
                for process in device.enumerate_processes()
                if process.name.lower() == "eim.exe"
            ]
            if len(matches) != 1 or int(matches[0].pid) != self.pid:
                raise EimSessionError("启动常驻会话前 E 家客户端 PID 已变化", retryable=False)
            frida_session = device.attach(self.pid)
            frida_session.on("detached", self._on_detached)
            script = frida_session.create_script(self._source())
            script.on("message", self._on_message)
            with self._guard:
                self._device = device
                self._frida_session = frida_session
                self._script = script
                self._online = True
                self.attach_count += 1
                self.load_count += 1
            self._publish(
                {
                    "event": "session_started",
                    "attached_pid": self.pid,
                    "attach_count": self.attach_count,
                    "load_count": self.load_count,
                }
            )
            script.load()
            warmup = getattr(self.message_factory, "warmup", None)
            if warmup:
                warmup()
        except EimSessionError:
            self._cleanup_partial(script, frida_session)
            self._terminate("E 家常驻会话启动失败")
            raise
        except Exception as exc:
            self._cleanup_partial(script, frida_session)
            reason = f"E 家常驻会话启动失败：{exc}"
            self._terminate(reason)
            raise EimSessionError(reason, retryable=False) from exc
        finally:
            with self._guard:
                self._starting = False

    def send(self, conversation: ConversationKey, text: str) -> AckReceipt:
        started_at = time.monotonic()
        acquired = False
        while not self._terminated.is_set():
            acquired = self._send_lock.acquire(timeout=0.2)
            if acquired:
                break
        if not acquired:
            raise EimSessionError("E 家常驻会话正在停止", retryable=False)
        try:
            self._require_ready()
            request_id = uuid.uuid4().hex
            spec = self.message_factory.build(conversation, text, request_id)
            cursor = self.ack_verifier.arm()
            pending = _PendingDispatch(threading.Event())
            with self._guard:
                self._pending[request_id] = pending
                script = self._script
            if script is None:
                self._remove_pending(request_id)
                raise EimSessionError("E 家常驻脚本不可用", retryable=True)

            dispatched = False
            try:
                result = script.exports_sync.enqueue(spec.script_payload)
                if result != "queued":
                    raise EimSessionError(f"E 家发送请求未入队：{result}", retryable=True)
                if not pending.event.wait(self.dispatch_timeout):
                    self._cancel_script_request(script, request_id)
                    raise EimSessionError("等待客户端原线程分派超时", retryable=True)
                if pending.error:
                    raise EimSendError(pending.error, retryable=pending.retryable)
                if not pending.dispatched:
                    raise EimSessionError("客户端原线程未确认分派", retryable=True)
                dispatched = True
                evidence = self.ack_verifier.verify(
                    cursor,
                    spec.message_id,
                    self.ack_timeout,
                    cancelled=self._terminated.is_set,
                )
                return AckReceipt(
                    spec.message_id,
                    evidence.builder_count,
                    evidence.ack_count,
                    evidence.ack_result,
                    time.monotonic() - started_at,
                )
            except EimSessionError:
                raise
            except Exception as exc:
                raise EimSendError(
                    f"E 家原生发送失败：{exc}",
                    retryable=not dispatched,
                ) from exc
            finally:
                self._remove_pending(request_id)
                if dispatched:
                    self._release_script_request(script, request_id)
        finally:
            self._send_lock.release()

    def online(self) -> bool:
        with self._guard:
            return self._online and not self._terminated.is_set()

    def ready(self) -> bool:
        return self.online() and self._ready.is_set()

    def close(self) -> None:
        with self._guard:
            if self._closed:
                return
            self._closed = True
            self._closing = True
            self._online = False
            self._ready.clear()
            self._terminated.set()
            script = self._script
            frida_session = self._frida_session
            pending = list(self._pending.values())
            self._script = None
            self._frida_session = None
        for item in pending:
            item.error = "E 家常驻会话正在停止"
            item.retryable = False
            item.event.set()
        if script is not None:
            try:
                script.exports_sync.stop()
            except Exception:
                pass
            try:
                script.unload()
            except Exception:
                pass
        if frida_session is not None:
            try:
                frida_session.detach()
            except Exception:
                pass
        self._publish_stopped("E 家常驻会话已关闭")

    def _source(self) -> str:
        if self.native_source is not None:
            return self.native_source
        native = Path(__file__).with_name("native")
        listener = (native / "listener.js").read_text(encoding="utf-8")
        runtime = (native / "runtime.js").read_text(encoding="utf-8").replace(
            "__EIM_VERSION_ADAPTER__",
            json.dumps(self.version_adapter.runtime_config(), ensure_ascii=True, separators=(",", ":")),
        )
        return f"{listener}\n\n{runtime}\n"

    def _on_message(self, message: dict[str, object], _data: bytes | None) -> None:
        if message.get("type") == "error":
            detail = str(message.get("stack") or message)
            self._publish({"event": "frida_error", "detail": detail})
            self._terminate(f"Frida 脚本错误：{detail}")
            return
        payload = message.get("payload")
        if message.get("type") != "send" or not isinstance(payload, dict):
            return
        event = str(payload.get("event") or "")
        request_id = str(payload.get("request_id") or "")
        if event == "outbound_message":
            observe = getattr(self.message_factory, "observe_message_id", None)
            if observe:
                observe(payload.get("message_id"))
        became_ready = False
        with self._guard:
            if event == "listener_ready":
                self._listener_ready = True
            elif event == "transport_ready":
                self._transport_ready = True
            elif event == "dispatch_context_ready":
                self._dispatch_ready = True
            pending = self._pending.get(request_id)
            if pending is not None and event == "send_dispatched":
                pending.dispatched = True
                pending.event.set()
            elif pending is not None and event == "send_failure":
                pending.error = str(payload.get("error") or "客户端原线程分派失败")
                pending.retryable = not bool(payload.get("dispatch_started"))
                pending.event.set()
            if (
                self._online
                and self._listener_ready
                and self._transport_ready
                and self._dispatch_ready
                and not self._ready_published
            ):
                self._ready.set()
                self._ready_published = True
                became_ready = True
        self._publish({str(key): value for key, value in payload.items()})
        if became_ready:
            self._publish(
                {
                    "event": "session_ready",
                    "attached_pid": self.pid,
                    "attach_count": self.attach_count,
                    "load_count": self.load_count,
                }
            )

    def _on_detached(self, reason, _crash=None) -> None:
        with self._guard:
            if self._closing:
                return
        self._terminate(f"Frida 会话已断开：{reason}")

    def _terminate(self, reason: str) -> None:
        with self._guard:
            if self._terminated.is_set():
                return
            self._terminated.set()
            self._online = False
            self._ready.clear()
            if not self._stop_reason:
                self._stop_reason = reason
            pending = list(self._pending.values())
        for item in pending:
            item.error = reason
            item.retryable = False
            item.event.set()
        self._publish_stopped(reason)

    def _publish_stopped(self, reason: str) -> None:
        with self._guard:
            if self._stopped_published:
                return
            self._stopped_published = True
        self._publish({"event": "session_stopped", "reason": reason, "attached_pid": self.pid})

    def _publish(self, payload: dict[str, object]) -> None:
        with self._guard:
            subscribers = tuple(self._subscribers)
        for callback in subscribers:
            try:
                callback(payload)
            except Exception:
                continue

    def _require_ready(self) -> None:
        if not self.ready():
            reason = self.stop_reason or "E 家常驻会话尚未就绪"
            raise EimSessionError(reason, retryable=not self._terminated.is_set())

    def _remove_pending(self, request_id: str) -> None:
        with self._guard:
            self._pending.pop(request_id, None)

    @staticmethod
    def _cancel_script_request(script, request_id: str) -> None:
        try:
            script.exports_sync.cancel(request_id)
        except Exception:
            pass

    @staticmethod
    def _release_script_request(script, request_id: str) -> None:
        try:
            script.exports_sync.release(request_id)
        except Exception:
            pass

    @staticmethod
    def _cleanup_partial(script, frida_session) -> None:
        if script is not None:
            try:
                script.unload()
            except Exception:
                pass
        if frida_session is not None:
            try:
                frida_session.detach()
            except Exception:
                pass


def _local_device():
    import frida

    return frida.get_local_device()
