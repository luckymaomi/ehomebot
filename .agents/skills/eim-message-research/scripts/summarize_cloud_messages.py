"""Decrypt and summarize message payload formats in eIM history captures.

Run with:
  mitmdump -q -nr <capture.mitm> -s summarize_cloud_messages.py

Set EIM_SHOW_PLAINTEXT=1 to print source identifiers and decoded text. That
output is sensitive and must never be redirected into the repository.
"""

import base64
import json
import os
from collections import Counter, defaultdict

from decrypt_cloud_capture import decode_form, decrypt_aes_ecb, match_request_key


TARGET = "/remote-message-client/message/queryRoamingDetail"
TEXT_HEADER = bytes(10)


def decode_content(record):
    encoded = record.get("aszMsgContent", "")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        return {"base64": False}, None

    zero_prefix = len(raw) - len(raw.lstrip(b"\x00"))
    summary = {
        "base64": True,
        "decoded_bytes": len(raw),
        "declared_length_matches": len(raw) == record.get("dwMsgLen"),
        "zero_prefix": zero_prefix,
    }
    text = None
    if record.get("cmsgType") in (0, 50) and raw.startswith(TEXT_HEADER):
        try:
            text = raw[len(TEXT_HEADER) :].rstrip(b"\x00").decode("utf-8")
        except UnicodeDecodeError:
            pass
    summary["text_decoded"] = text is not None
    return summary, text


class MessageSummary:
    def __init__(self):
        self.show_plaintext = os.environ.get("EIM_SHOW_PLAINTEXT") == "1"
        self.stats = defaultdict(Counter)

    def response(self, flow):
        if flow.request.path.split("?", 1)[0] != TARGET or flow.response is None:
            return
        form = decode_form(flow.request.get_text(strict=False) or "")
        match = match_request_key(form.get("jsonData", ""), form.get("signature", ""), 10_000)
        if match is None:
            return
        _index, random_string, _order = match
        try:
            envelope = json.loads(flow.response.get_text(strict=False) or "{}")
            records = json.loads(decrypt_aes_ecb(envelope["objRes"], random_string))
        except (KeyError, ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError):
            return
        if not isinstance(records, list):
            return

        for record in records:
            if not isinstance(record, dict):
                continue
            message_type = record.get("cmsgType")
            content, text = decode_content(record)
            signature = json.dumps(content, sort_keys=True, separators=(",", ":"))
            self.stats[message_type][signature] += 1
            if self.show_plaintext:
                item = {
                    "conversation_type": "group" if record.get("aszGroupId") else "personal",
                    "conversation_id": record.get("aszGroupId") or None,
                    "conversation_title": None,
                    "sender_id": record.get("dwSrcUserId"),
                    "sender_name": None,
                    "sent_at": record.get("dwSendTime"),
                    "message_id": record.get("dwMsgId"),
                    "message_type": message_type,
                    "text": text,
                    "content_diagnostic": content,
                }
                print("EIM_CLOUD_MESSAGE " + json.dumps(item, ensure_ascii=False, separators=(",", ":")))

    def done(self):
        result = {}
        for message_type, variants in sorted(self.stats.items(), key=lambda item: str(item[0])):
            result[str(message_type)] = [
                {"count": count, **json.loads(signature)}
                for signature, count in variants.most_common()
            ]
        print("EIM_CLOUD_CONTENT " + json.dumps(result, separators=(",", ":")))


addons = [MessageSummary()]
