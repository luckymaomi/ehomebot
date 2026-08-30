"""Recover eIM request keys from its deterministic PRNG and decrypt captures.

Run with:
  mitmdump -q -nr <capture.mitm> -s decrypt_cloud_capture.py

By default the addon prints only derived structure. Set
EIM_SHOW_PLAINTEXT=1 to print the recovered request random string and
decrypted request/response payloads. That output is sensitive and must never
be redirected into the repository.
"""

import base64
import hashlib
import json
import os
import urllib.parse

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


TARGETS = (
    "/remote-message-client/message/",
    "/login-im-service/imService/getOneImService",
    "/login-im-service/imService/getOneImServiceV2",
)
ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
DEFAULT_KEY_LIMIT = 10_000


def generated_keys(limit):
    """Yield the 16-character keys produced by the client's MSVC rand stream."""
    state = 1
    for index in range(limit):
        chars = []
        for _unused in range(16):
            state = (state * 214013 + 2531011) & 0xFFFFFFFF
            value = (state >> 16) & 0x7FFF
            chars.append(ALPHABET[value % len(ALPHABET)])
        yield index, "".join(chars).encode("ascii")


def decode_form(body):
    values = urllib.parse.parse_qs(body, keep_blank_values=True)
    return {key: items[-1] for key, items in values.items()}


def match_request_key(json_data, signature, limit):
    serialized = json_data.encode("utf-8")
    for index, random_string in generated_keys(limit):
        candidates = {
            "jsonData+random": serialized + random_string,
            "random+jsonData": random_string + serialized,
        }
        for order, value in candidates.items():
            if hashlib.sha256(value).hexdigest() == signature:
                return index, random_string, order
    return None


def decrypt_ciphertext(ciphertext, key, mode):
    decryptor = Cipher(algorithms.AES(key), mode).decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    if not padded:
        raise ValueError("empty padded plaintext")
    padding = padded[-1]
    if padding < 1 or padding > 16 or padded[-padding:] != bytes([padding]) * padding:
        raise ValueError("invalid PKCS#7 padding")
    return padded[:-padding]


def decrypt_aes_ecb(value, random_string):
    ciphertext = base64.b64decode(value, validate=True)
    key = hashlib.md5(random_string).digest()
    return decrypt_ciphertext(ciphertext, key, modes.ECB())


def request_decryption_candidates(value, random_string):
    ciphertext = base64.b64decode(value, validate=True)
    key_candidates = {
        "random.raw": random_string,
        "random.md5": hashlib.md5(random_string).digest(),
        "random.sha256.first16": hashlib.sha256(random_string).digest()[:16],
        "random.sha256.last16": hashlib.sha256(random_string).digest()[-16:],
    }
    configured_passphrase = os.environ.get("EIM_DATA_PASSPHRASE")
    if configured_passphrase:
        passphrase = configured_passphrase.encode("utf-8")
        key_candidates["passphrase.md5"] = hashlib.md5(passphrase).digest()
        if len(passphrase) in (16, 24, 32):
            key_candidates["passphrase.raw"] = passphrase

    matches = []
    for key_name, key in key_candidates.items():
        mode_candidates = {
            "ECB": modes.ECB(),
            "CBC.zero": modes.CBC(bytes(16)),
            "CBC.key": modes.CBC(key[:16]),
            "CBC.random": modes.CBC(random_string),
        }
        for mode_name, mode in mode_candidates.items():
            try:
                plain = decrypt_ciphertext(ciphertext, key, mode)
            except ValueError:
                continue
            summary = plaintext_summary(plain)
            if summary.get("utf8"):
                matches.append((f"{key_name}/{mode_name}", plain, summary))

        if len(ciphertext) > 16:
            try:
                plain = decrypt_ciphertext(ciphertext[16:], key, modes.CBC(ciphertext[:16]))
            except ValueError:
                continue
            summary = plaintext_summary(plain)
            if summary.get("utf8"):
                matches.append((f"{key_name}/CBC.prefixed_iv", plain, summary))
    return matches


def value_shape(value):
    if isinstance(value, dict):
        return {
            "kind": "object",
            "keys": list(value),
            "types": {key: type(item).__name__ for key, item in value.items()},
        }
    if isinstance(value, list):
        item_shapes = []
        for item in value:
            shape = {"kind": type(item).__name__}
            if isinstance(item, dict):
                shape["keys"] = list(item)
                shape["types"] = {key: type(child).__name__ for key, child in item.items()}
            if shape not in item_shapes:
                item_shapes.append(shape)
        return {"kind": "array", "length": len(value), "item_shapes": item_shapes}
    return {"kind": type(value).__name__}


def plaintext_summary(value):
    summary = {"bytes": len(value)}
    try:
        text = value.decode("utf-8")
    except UnicodeDecodeError:
        summary["utf8"] = False
        return summary
    summary["utf8"] = True
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        summary["json"] = False
        return summary
    summary["json"] = True
    summary["shape"] = value_shape(payload)
    return summary


class CaptureDecryptor:
    def __init__(self):
        self.limit = int(os.environ.get("EIM_PRNG_LIMIT", DEFAULT_KEY_LIMIT))
        self.show_plaintext = os.environ.get("EIM_SHOW_PLAINTEXT") == "1"

    def response(self, flow):
        if not any(target in flow.request.path for target in TARGETS) or flow.response is None:
            return
        form = decode_form(flow.request.get_text(strict=False) or "")
        required = {"data", "sign", "jsonData", "signature"}
        if not required.issubset(form):
            return

        match = match_request_key(form["jsonData"], form["signature"], self.limit)
        result = {
            "path": flow.request.path.split("?", 1)[0],
            "started_at": flow.request.timestamp_start,
            "key_matched": match is not None,
        }
        if match is None:
            print("EIM_DECRYPT " + json.dumps(result, separators=(",", ":")))
            return

        key_index, random_string, order = match
        result.update({"prng_index": key_index, "signature_order": order})
        try:
            request_matches = request_decryption_candidates(form["data"], random_string)
        except (ValueError, TypeError) as error:
            request_matches = []
            result["request_error"] = str(error)
        result["request_candidates"] = [
            {"cipher": cipher, **summary}
            for cipher, _plain, summary in request_matches
        ]

        try:
            envelope = json.loads(flow.response.get_text(strict=False) or "{}")
            response_plain = decrypt_aes_ecb(envelope["objRes"], random_string)
            result["response_plain"] = plaintext_summary(response_plain)
        except (KeyError, ValueError, TypeError, json.JSONDecodeError) as error:
            response_plain = None
            result["response_error"] = str(error)

        if self.show_plaintext:
            result["random_string"] = random_string.decode("ascii")
            result["request_plaintexts"] = [
                {"cipher": cipher, "text": plain.decode("utf-8")}
                for cipher, plain, _summary in request_matches
            ]
            if response_plain is not None:
                result["response_plaintext"] = response_plain.decode("utf-8", errors="replace")
        print("EIM_DECRYPT " + json.dumps(result, ensure_ascii=False, separators=(",", ":")))


addons = [CaptureDecryptor()]
