"""mitmdump addon that summarizes every Ehome four-field HTTP envelope."""

import base64
import json
import urllib.parse
from collections import Counter, defaultdict


def decoded_length(value):
    try:
        return len(base64.b64decode(value, validate=True))
    except Exception:
        return None


def json_shape(value):
    if isinstance(value, dict):
        return {"kind": "object", "keys": list(value)}
    if isinstance(value, list):
        return {"kind": "array", "length": len(value)}
    return {"kind": type(value).__name__}


class EnvelopeSummary:
    def __init__(self):
        self.paths = defaultdict(Counter)

    def response(self, flow):
        if flow.request.method != "POST":
            return
        content_type = flow.request.headers.get("Content-Type", "").lower()
        if "application/x-www-form-urlencoded" not in content_type:
            return
        values = urllib.parse.parse_qs(flow.request.get_text(strict=False) or "", keep_blank_values=True)
        if set(values) != {"data", "sign", "jsonData", "signature"}:
            return

        form = {key: items[-1] for key, items in values.items()}
        try:
            payload = json.loads(form["jsonData"])
            shape = json_shape(payload)
        except json.JSONDecodeError:
            shape = {"kind": "invalid"}

        request_headers = {key.lower() for key in flow.request.headers.keys()}
        item = {
            "data_decoded": decoded_length(form["data"]),
            "sign_decoded": decoded_length(form["sign"]),
            "signature_chars": len(form["signature"]),
            "json_bytes": len(form["jsonData"].encode("utf-8")),
            "json_shape": shape,
            "has_cookie": "cookie" in request_headers,
            "has_authorization": "authorization" in request_headers,
            "http_status": flow.response.status_code if flow.response else None,
        }
        self.paths[flow.request.path.split("?", 1)[0]][json.dumps(item, sort_keys=True)] += 1

    def done(self):
        result = {}
        for path, variants in sorted(self.paths.items()):
            result[path] = [
                {"count": count, **json.loads(encoded)}
                for encoded, count in variants.most_common()
            ]
        print("EIM_ENVELOPES " + json.dumps(result, ensure_ascii=False, separators=(",", ":")))


addons = [EnvelopeSummary()]
