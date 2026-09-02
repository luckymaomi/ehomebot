"""Print redacted shape information for queryRoamingDetail payloads in a mitm capture."""

from __future__ import annotations

import base64
import hashlib
import json
import sys
import urllib.parse
from collections import Counter, defaultdict

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from mitmproxy import http

ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def generated_random_strings(limit: int = 10000):
    state = 1
    for _ in range(limit):
        chars = []
        for _ in range(16):
            state = (state * 214013 + 2531011) & 0xFFFFFFFF
            chars.append(ALPHABET[((state >> 16) & 0x7FFF) % 62])
        yield "".join(chars).encode("ascii")


def decode_response(flow: http.HTTPFlow):
    values = urllib.parse.parse_qs(flow.request.get_text(strict=False) or "", keep_blank_values=True)
    form = {key: items[-1] for key, items in values.items()}
    try:
        business = form["jsonData"].encode("utf-8")
        signature = form["signature"]
        envelope = json.loads(flow.response.get_text(strict=False) or "{}")
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None
    for random_string in generated_random_strings():
        if hashlib.sha256(business + random_string).hexdigest() != signature:
            continue
        try:
            encrypted = base64.b64decode(envelope["objRes"], validate=True)
            decryptor = Cipher(algorithms.AES(hashlib.md5(random_string).digest()), modes.ECB()).decryptor()
            padded = decryptor.update(encrypted) + decryptor.finalize()
            padding = padded[-1]
            plain = padded[:-padding]
            return json.loads(plain.decode("utf-8"))
        except (KeyError, TypeError, ValueError, IndexError, UnicodeDecodeError, json.JSONDecodeError):
            return None
    return None


def _shape(value):
    if isinstance(value, dict):
        return {key: type(item).__name__ for key, item in sorted(value.items())}
    return {"root": type(value).__name__}


def _binary_profile(raw: bytes):
    runs = []
    start = None
    for index, value in enumerate(raw):
        printable = 32 <= value < 127
        if printable and start is None:
            start = index
        if start is not None and (not printable or index == len(raw) - 1):
            end = index if printable and index == len(raw) - 1 else index - 1
            segment = raw[start:end + 1]
            text = segment.decode("ascii")
            runs.append({
                "offset": start,
                "length": len(segment),
                "hex_chars": sum(char in "0123456789abcdefABCDEF" for char in text),
                "alnum_chars": sum(char.isalnum() for char in text),
                "has_extension": any(marker in text.lower() for marker in (".jpg", ".jpeg", ".png", ".gif", ".mp4", ".pdf", ".doc", ".xls")),
            })
            start = None
    return runs


class Inspector:
    def __init__(self):
        self.endpoints = Counter()
        self.types = Counter()
        self.shapes = defaultdict(Counter)
        self.payloads = Counter()

    def response(self, flow: http.HTTPFlow):
        endpoint = flow.request.path.rstrip("/").rsplit("/", 1)[-1]
        if endpoint not in {"queryMsgSession", "queryRoamingDetail"} or flow.response.status_code != 200:
            return
        self.endpoints[endpoint] += 1
        value = decode_response(flow)
        if endpoint != "queryRoamingDetail" or not isinstance(value, list):
            self.payloads[endpoint] += 1
            return
        for item in value:
            if not isinstance(item, dict):
                continue
            message_type = str(item.get("cmsgType", ""))
            encoded = item.get("aszMsgContent", "")
            try:
                raw = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError):
                raw = b""
            self.types[message_type] += 1
            self.shapes[message_type][json.dumps({
                "length": len(raw),
                "prefix_hex": raw[:16].hex(),
                "utf8": _utf8_shape(raw),
                "control_bytes": {str(value): raw.count(bytes([value])) for value in range(32) if raw.count(bytes([value]))},
                "printable_runs": _binary_profile(raw),
            }, ensure_ascii=False, sort_keys=True)] += 1

    def done(self):
        print(json.dumps({
            "endpoints": dict(self.endpoints),
            "decoded_payloads": dict(self.payloads),
            "detail_message_types": dict(self.types),
            "detail_payload_shapes": {
                message_type: dict(shapes) for message_type, shapes in self.shapes.items()
            },
        }, ensure_ascii=False, sort_keys=True))


def _utf8_shape(raw: bytes):
    try:
        text = raw.rstrip(b"\0").decode("utf-8")
    except UnicodeDecodeError:
        return None
    if len(text) > 200:
        return {"kind": "text", "length": len(text), "profile": _text_profile(text)}
    try:
        value = json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {"kind": "text", "length": len(text), "profile": _text_profile(text)}
    return {"kind": "json", "shape": _shape(value)}


def _text_profile(text: str):
    return {
        "ascii": all(ord(char) < 128 for char in text),
        "has_url": "http://" in text or "https://" in text,
        "has_path_separator": "/" in text or "\\" in text,
        "has_filename_extension": any(marker in text.lower() for marker in (".jpg", ".jpeg", ".png", ".gif", ".mp4", ".pdf", ".doc", ".xls", ".zip")),
        "newline_count": text.count("\n"),
        "delimiter_counts": {marker: text.count(marker) for marker in ("|", ";", ",", "=", ":")},
    }


addons = [Inspector()]
