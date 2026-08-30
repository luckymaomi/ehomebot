"""mitmdump addon that prints complete eIM history API requests and responses.

Run with:
  mitmdump -q -nr <capture.mitm> -s dump_cloud_flows.py

Output contains live identifiers, request crypto fields, and encrypted responses.
Never redirect it into the repository.
"""

import json
import sys
from urllib.parse import urlsplit


TARGET = "/remote-message-client/message/"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def response(flow):
    if TARGET not in flow.request.path:
        return

    item = {
        "started_at": flow.request.timestamp_start,
        "method": flow.request.method,
        "scheme": flow.request.scheme,
        "host": flow.request.host,
        "path": urlsplit(flow.request.pretty_url).path,
        "request_headers": dict(flow.request.headers.items(multi=True)),
        "request_body": flow.request.get_text(strict=False) or "",
        "status_code": flow.response.status_code if flow.response else None,
        "response_headers": dict(flow.response.headers.items(multi=True)) if flow.response else {},
        "response_body": flow.response.get_text(strict=False) if flow.response else "",
    }
    print("EIM_FLOW " + json.dumps(item, ensure_ascii=False, separators=(",", ":")))
