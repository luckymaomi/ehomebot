"""Inspect captured eIM service-discovery HTTP flows.

Run with:
  mitmdump -q -nr <capture.mitm> -s inspect_im_service_flows.py

Set EIM_SHOW_PLAINTEXT=1 only when sensitive local output is acceptable.
"""

import json
import os
import sys
import urllib.parse


TARGETS = (
    "/login-im-service/imService/getOneImService",
    "/login-im-service/imService/getOneImServiceV2",
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def json_value(text):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def shape(value):
    if isinstance(value, dict):
        return {
            "kind": "object",
            "keys": list(value),
            "types": {key: type(item).__name__ for key, item in value.items()},
        }
    if isinstance(value, list):
        return {"kind": "array", "length": len(value)}
    return {"kind": type(value).__name__}


class Inspector:
    def __init__(self):
        self.show_plaintext = os.environ.get("EIM_SHOW_PLAINTEXT") == "1"
        self.matches = 0

    def response(self, flow):
        path = flow.request.path.split("?", 1)[0]
        if path not in TARGETS:
            return
        self.matches += 1
        request_text = flow.request.get_text(strict=False) or ""
        response_text = flow.response.get_text(strict=False) if flow.response else ""
        content_type = flow.request.headers.get("content-type", "")
        request_json = json_value(request_text)
        form = urllib.parse.parse_qs(request_text, keep_blank_values=True)
        response_json = json_value(response_text)
        item = {
            "started_at": flow.request.timestamp_start,
            "method": flow.request.method,
            "scheme": flow.request.scheme,
            "host": flow.request.host,
            "path": path,
            "content_type": content_type,
            "request_header_names": sorted(key.lower() for key in flow.request.headers),
            "request_json_shape": shape(request_json) if request_json is not None else None,
            "request_form_fields": sorted(form),
            "status_code": flow.response.status_code if flow.response else None,
            "response_json_shape": shape(response_json) if response_json is not None else None,
        }
        if self.show_plaintext:
            item["request_body"] = request_text
            item["response_body"] = response_text
            item["request_headers"] = dict(flow.request.headers)
        print("EIM_IM_SERVICE_FLOW " + json.dumps(item, ensure_ascii=False, separators=(",", ":")))

    def done(self):
        print("EIM_IM_SERVICE_SUMMARY " + json.dumps({"matches": self.matches}, separators=(",", ":")))


addons = [Inspector()]
