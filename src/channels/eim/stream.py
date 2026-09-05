from __future__ import annotations

import json
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from channels.inbound.eim import message_from_msgnotice
from channels.outbound.correlation import OutboundCorrelation
from channels.outbound.mapping import message_from_sendmsg


class EimMessageSource:
    """Owns one eIM event stream and publishes normalized Runtime messages."""

    def __init__(
        self,
        script=None,
        *,
        python_executable=None,
        bot_name="",
        correlation: OutboundCorrelation | None = None,
        status_handler=None,
        message_observer=None,
        workers=8,
    ):
        root = Path(__file__).resolve().parents[3]
        default_script = root / "src" / "channels" / "eim" / "native" / "listener.py"
        self.script = str(script or default_script)
        self.python_executable = python_executable or sys.executable
        self.bot_name = bot_name
        self.correlation = correlation or OutboundCorrelation()
        self.status_handler = status_handler
        self.message_observer = message_observer
        self.process = None
        self.handler = None
        self._thread = None
        self._ready = threading.Event()
        self._workers = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="ehome-message")
        self._closing = False

    def subscribe(self, handler):
        self.handler = handler
        self.process = subprocess.Popen(
            [self.python_executable, "-X", "utf8", self.script],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self._thread = threading.Thread(target=self._read, name="ehome-channel", daemon=True)
        self._thread.start()

    def _read(self):
        if not self.process or not self.process.stdout:
            return
        for line in self.process.stdout:
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                self._status({"event": "listener_text", "text": line.strip()})
                continue
            event = payload.get("event")
            if event == "listener_ready":
                self._ready.set()
            elif event in {"listener_stopped", "frida_error"}:
                self._ready.clear()
            self._status(payload)
            try:
                if event == "inbound_message":
                    self._submit(message_from_msgnotice(payload, bot_name=self.bot_name), dispatch=True)
                elif event == "outbound_message":
                    provisional = message_from_sendmsg(payload, origin="operator")
                    delivery_id = self.correlation.consume(provisional.conversation, provisional.text)
                    origin = "automation" if delivery_id else "operator"
                    metadata = dict(payload)
                    if delivery_id:
                        metadata["delivery_id"] = delivery_id
                    message = message_from_sendmsg(metadata, origin=origin)
                    self._submit(message, dispatch=origin == "operator")
            except ValueError:
                continue
        self._ready.clear()
        if not self._closing:
            self._status({"event": "channel_stopped", "returncode": self.process.poll() if self.process else None})

    def _submit(self, message, *, dispatch: bool) -> None:
        self._workers.submit(self._dispatch, message, dispatch)

    def _dispatch(self, message, dispatch: bool) -> None:
        if self.message_observer:
            self.message_observer(message)
        if dispatch and self.handler:
            self.handler(message)

    def _status(self, payload: dict[str, object]) -> None:
        if self.status_handler and (payload.get("event") != "listener_text" or payload.get("text")):
            self.status_handler(payload)

    def online(self) -> bool:
        return bool(self.process and self.process.poll() is None)

    def ready(self) -> bool:
        return self._ready.is_set()

    def close(self):
        self._closing = True
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self._workers.shutdown(wait=True, cancel_futures=True)
        self.process = None
        self._ready.clear()
