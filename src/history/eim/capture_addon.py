"""mitmdump addon: validate live cloud authentication and wait for a graceful stop."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import sys
import threading
from pathlib import Path
from urllib.parse import parse_qs

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from mitmproxy import ctx

ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
HISTORY_ENDPOINTS = {"queryMsgSession", "queryRoamingDetail"}
REQUIRED_AUTH_FIELDS = {"deviceId", "ssotoken", "type", "username"}
OUTPUT_PREFIX = "EHOMEBOT_CAPTURE "


def generated_strings(limit: int = 10000):
    state = 1
    for _ in range(limit):
        chars = []
        for _ in range(16):
            state = (state * 214013 + 2531011) & 0xFFFFFFFF
            chars.append(ALPHABET[((state >> 16) & 0x7FFF) % 62])
        yield "".join(chars).encode("ascii")


def recover_authentication(form: dict[str, str]) -> dict | None:
    try:
        json_data = form["jsonData"].encode("utf-8")
        signature = form["signature"]
        encrypted = form["data"]
    except (KeyError, AttributeError):
        return None
    for random_string in generated_strings():
        if hashlib.sha256(json_data + random_string).hexdigest() != signature:
            continue
        try:
            decryptor = Cipher(algorithms.AES(random_string), modes.ECB()).decryptor()
            padded = decryptor.update(base64.b64decode(encrypted, validate=True)) + decryptor.finalize()
            padding = padded[-1]
            if not 1 <= padding <= 16 or padded[-padding:] != bytes([padding]) * padding:
                return None
            value = json.loads(padded[:-padding].decode("utf-8"))
        except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        return value if isinstance(value, dict) else None
    return None


class Capture:
    def __init__(self):
        self.captured = False
        self.finished = False
        self.event_loop = None
        self.status_path = Path(os.environ["EHOMEBOT_CAPTURE_STATUS"])

    def running(self):
        self.event_loop = asyncio.get_running_loop()
        threading.Thread(target=self.wait_for_stop, daemon=True).start()

    def wait_for_stop(self):
        sys.stdin.readline()
        if self.event_loop is not None:
            self.event_loop.call_soon_threadsafe(self.shutdown)

    def response(self, flow):
        if self.captured or self.finished:
            return
        endpoint = flow.request.path.rstrip("/").rsplit("/", 1)[-1]
        if endpoint not in HISTORY_ENDPOINTS:
            return
        if flow.response.status_code == 401:
            self.emit("logged_out")
            self.shutdown()
            return
        if not 200 <= flow.response.status_code < 300:
            return
        try:
            envelope = json.loads(flow.response.get_text(strict=False) or "{}")
            values = parse_qs(flow.request.get_text(strict=False) or "", keep_blank_values=True)
            authentication = recover_authentication({key: items[-1] for key, items in values.items()})
        except (TypeError, ValueError, json.JSONDecodeError):
            return
        if envelope.get("intRes") != 0 or not envelope.get("objRes"):
            return
        if not isinstance(authentication, dict) or not REQUIRED_AUTH_FIELDS.issubset(authentication):
            return
        self.captured = True
        self.status_path.parent.mkdir(parents=True, exist_ok=True)
        self.status_path.write_text(json.dumps({"status": "captured"}, separators=(",", ":")), encoding="utf-8")
        self.emit("captured", authentication=authentication)

    @staticmethod
    def emit(status: str, **details):
        print(OUTPUT_PREFIX + json.dumps({"status": status, **details}, ensure_ascii=False, separators=(",", ":")), flush=True)

    def shutdown(self):
        if self.finished:
            return
        self.finished = True
        ctx.master.shutdown()


addons = [Capture()]
