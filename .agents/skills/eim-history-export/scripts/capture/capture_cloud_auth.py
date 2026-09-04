"""Capture one valid cloud-history request from the currently logged-in eIM."""

import asyncio
import base64
import contextlib
import io
import json
import os
import sys
import threading
from pathlib import Path

from mitmproxy import ctx

SCRIPT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_ROOT / "cloud"))
sys.path.insert(0, str(SCRIPT_ROOT / "runtime"))

from eim_cloud_protocol import decode_form, recover_authentication
from eim_runtime import logged_in_eim


HISTORY_ENDPOINTS = {"queryMsgSession", "queryRoamingDetail"}
REQUIRED_AUTH_FIELDS = {"deviceId", "ssotoken", "type", "username"}
VALID_MESSAGE = base64.b64decode(
    "5bey5qOA5rWL5Yiw5pyJ5pWI5Y6G5Y+y5pWw5o2u44CC5a6M5oiQ5pON5L2c5ZCO5oyJIEVudGVyIOe7p+e7reOAgg=="
).decode("utf-8")
NOT_FOUND_MESSAGE = base64.b64decode(
    "6L+Y5rKh5pyJ5qOA5rWL5Yiw5pyJ5pWI5Y6G5Y+y5pWw5o2u44CC6K+35ZyoIGVJTSDkuK3miZPlvIDogYrlpKnlubblkJHkuIrnv7vliqjvvIzlrozmiJDlkI7lho3mrKHmjIkgRW50ZXLjgII="
).decode("utf-8")


def emit(status, **details):
    payload = {"status": status, **details}
    print(
        "EIM_CLOUD_CAPTURE "
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        flush=True,
    )


def eim_is_logged_in():
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            logged_in_eim()
    except SystemExit:
        return False
    return True


class CurrentCloudAuthenticationCapture:
    def __init__(self):
        self.finished = False
        self.monitor_task = None
        self.event_loop = None
        self.valid_endpoint = None
        status_path = os.environ.get("EIM_CLOUD_CAPTURE_STATUS")
        self.status_path = Path(status_path).resolve() if status_path else None

    def running(self):
        self.event_loop = asyncio.get_running_loop()
        self.monitor_task = asyncio.create_task(self.monitor())
        threading.Thread(target=self.wait_for_confirmation, daemon=True).start()

    async def monitor(self):
        while not self.finished:
            try:
                if not eim_is_logged_in():
                    self.finish("logged_out")
                    return
            except Exception as error:
                self.finish("runtime_error", error_type=type(error).__name__)
                return
            await asyncio.sleep(2)

    def wait_for_confirmation(self):
        while not self.finished:
            confirmation = sys.stdin.readline()
            if confirmation == "":
                self.finish_from_thread("input_closed")
                return
            if self.valid_endpoint:
                self.finish_from_thread("captured", endpoint=self.valid_endpoint)
                return
            print(NOT_FOUND_MESSAGE, flush=True)

    def finish_from_thread(self, status, **details):
        if self.event_loop is None:
            return
        self.event_loop.call_soon_threadsafe(lambda: self.finish(status, **details))

    def response(self, flow):
        if self.finished or self.valid_endpoint:
            return
        endpoint = flow.request.path.rstrip("/").rsplit("/", 1)[-1]
        if endpoint not in HISTORY_ENDPOINTS:
            return
        if flow.response.status_code == 401:
            self.finish("logged_out")
            return
        if flow.response.status_code < 200 or flow.response.status_code >= 300:
            return
        try:
            envelope = json.loads(flow.response.get_text(strict=False) or "{}")
            form = decode_form(flow.request.get_text(strict=False) or "")
            authentication = recover_authentication(form)
        except (TypeError, ValueError, json.JSONDecodeError):
            return
        if envelope.get("intRes") != 0 or not envelope.get("objRes"):
            return
        if not isinstance(authentication, dict) or not REQUIRED_AUTH_FIELDS.issubset(authentication):
            return
        self.valid_endpoint = endpoint
        print(VALID_MESSAGE, flush=True)

    def finish(self, status, **details):
        if self.finished:
            return
        self.finished = True
        payload = {"status": status, **details}
        if self.status_path is not None:
            self.status_path.write_text(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
        else:
            emit(status, **details)
        self.event_loop.call_later(0.2, ctx.master.shutdown)

    def done(self):
        if self.monitor_task is not None:
            self.monitor_task.cancel()


addons = [CurrentCloudAuthenticationCapture()]
