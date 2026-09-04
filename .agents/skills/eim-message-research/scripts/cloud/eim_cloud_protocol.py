"""Protocol primitives required by the eIM cloud-history exporter."""

import base64
import hashlib
import json
import secrets
import sys
import urllib.parse
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import load_pem_public_key

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))

from eim_runtime import configured_path


BASE_URL = "https://ehm.csair.com/remote-message-client/message/"
ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
TEXT_HEADER = bytes(10)


def generated_random_strings(limit):
    state = 1
    for _index in range(limit):
        chars = []
        for _unused in range(16):
            state = (state * 214013 + 2531011) & 0xFFFFFFFF
            value = (state >> 16) & 0x7FFF
            chars.append(ALPHABET[value % len(ALPHABET)])
        yield "".join(chars).encode("ascii")


def decode_form(body):
    values = urllib.parse.parse_qs(body, keep_blank_values=True)
    return {key: items[-1] for key, items in values.items()}


def decrypt_pkcs7_aes_ecb(value, key):
    ciphertext = base64.b64decode(value, validate=True)
    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    if not padded:
        raise ValueError("empty encrypted value")
    padding = padded[-1]
    if padding < 1 or padding > 16 or padded[-padding:] != bytes([padding]) * padding:
        raise ValueError("invalid PKCS#7 padding")
    return padded[:-padding]


def recover_authentication(form, limit=10_000):
    try:
        json_data = form["jsonData"].encode("utf-8")
        signature = form["signature"]
        encrypted = form["data"]
    except (KeyError, AttributeError):
        return None

    for random_string in generated_random_strings(limit):
        if hashlib.sha256(json_data + random_string).hexdigest() != signature:
            continue
        try:
            plaintext = decrypt_pkcs7_aes_ecb(encrypted, random_string)
            authentication = json.loads(plaintext)
        except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
            return None
        return authentication if isinstance(authentication, dict) else None
    return None


def configured_public_key():
    config = configured_path().read_text(encoding="utf-8")
    for line in config.splitlines():
        if line.startswith("RSA_PUBLIC_KEY"):
            pem = bytes.fromhex(line.split("=", 1)[1].strip())
            return load_pem_public_key(pem)
    raise RuntimeError("RSA_PUBLIC_KEY not found")


def fresh_random_string():
    while True:
        value = "".join(secrets.choice(ALPHABET) for _unused in range(16)).encode("ascii")
        if b"\x00" not in hashlib.md5(value).digest():
            return value


def decode_content(record):
    encoded = record.get("aszMsgContent", "")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        return ""
    if record.get("cmsgType") not in (0, 50) or not raw.startswith(TEXT_HEADER):
        return ""
    try:
        return raw[len(TEXT_HEADER) :].rstrip(b"\x00").decode("utf-8")
    except UnicodeDecodeError:
        return ""
