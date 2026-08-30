"""mitmdump addon that reports eIM history API structure without field values."""

import base64
import json
import re
import urllib.parse
from collections import defaultdict


TARGETS = {
    "/remote-message-client/message/queryMsgSession",
    "/remote-message-client/message/queryRoamingDetail",
}


def type_name(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def value_shape(value):
    if isinstance(value, dict):
        return {
            "kind": "object",
            "keys": list(value),
            "types": {key: type_name(item) for key, item in value.items()},
        }
    if isinstance(value, list):
        item_shapes = []
        for item in value:
            shape = {"kind": type_name(item)}
            if isinstance(item, dict):
                shape["keys"] = list(item)
                shape["types"] = {key: type_name(child) for key, child in item.items()}
            if shape not in item_shapes:
                item_shapes.append(shape)
        return {"kind": "array", "length": len(value), "item_shapes": item_shapes}
    return {"kind": type_name(value)}


def has_json_whitespace_outside_strings(text):
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char in " \t\r\n":
            return True
    return False


def decoded_length(value):
    try:
        return len(base64.b64decode(value, validate=True))
    except Exception:
        return None


class Probe:
    def __init__(self):
        self.samples = defaultdict(list)

    def response(self, flow):
        path = flow.request.path.split("?", 1)[0]
        if path not in TARGETS:
            return

        form = urllib.parse.parse_qs(flow.request.get_text(strict=False) or "", keep_blank_values=True)
        json_text = form.get("jsonData", [""])[-1]
        try:
            payload = json.loads(json_text)
        except json.JSONDecodeError:
            payload = None

        shape = {"kind": "invalid"}
        compact_utf8 = None
        compact_ascii = None
        if payload is not None:
            compact_utf8 = json_text == json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            compact_ascii = json_text == json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
            shape = value_shape(payload)
            if isinstance(payload, dict):
                shape["keys_sorted"] = list(payload) == sorted(payload)
                for key, value in payload.items():
                    if isinstance(value, list):
                        shape[f"{key}_shape"] = value_shape(value)

        header_names = sorted({key.lower() for key in flow.request.headers.keys()})
        response_keys = []
        response_types = {}
        response_success = False
        if flow.response is not None:
            try:
                envelope = json.loads(flow.response.get_text(strict=False) or "")
            except json.JSONDecodeError:
                envelope = None
            if isinstance(envelope, dict):
                response_keys = list(envelope)
                response_types = {key: type_name(value) for key, value in envelope.items()}
                response_success = envelope.get("intRes") == 0

        data = form.get("data", [""])[-1]
        sign = form.get("sign", [""])[-1]
        signature = form.get("signature", [""])[-1]
        self.samples[path].append(
            {
                "form_fields": sorted(form),
                "form_value_counts": {key: len(values) for key, values in sorted(form.items())},
                "json_length": len(json_text.encode("utf-8")),
                "json_non_ascii_count": sum(ord(char) > 127 for char in json_text),
                "json_has_whitespace_outside_strings": has_json_whitespace_outside_strings(json_text),
                "compact_utf8_exact": compact_utf8,
                "compact_ascii_exact": compact_ascii,
                "json_shape": shape,
                "data_base64_length": len(data),
                "data_decoded_length": decoded_length(data),
                "sign_base64_length": len(sign),
                "sign_decoded_length": decoded_length(sign),
                "signature_length": len(signature),
                "signature_is_lower_hex": bool(re.fullmatch(r"[0-9a-f]+", signature)),
                "request_header_names": header_names,
                "has_cookie": "cookie" in header_names,
                "has_authorization": "authorization" in header_names,
                "response_keys": response_keys,
                "response_types": response_types,
                "response_success": response_success,
            }
        )

    def done(self):
        summary = {}
        for path, samples in sorted(self.samples.items()):
            unique = []
            seen = set()
            for sample in samples:
                encoded = json.dumps(sample, ensure_ascii=False, sort_keys=True)
                if encoded not in seen:
                    seen.add(encoded)
                    unique.append(sample)
            summary[path] = {"sample_count": len(samples), "distinct_structures": unique}
        print("EIM_SAFE_STRUCTURE " + json.dumps(summary, ensure_ascii=False, separators=(",", ":")))


addons = [Probe()]
