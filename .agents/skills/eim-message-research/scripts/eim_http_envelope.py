"""Reusable primitives for the confirmed eIM HTTP authentication envelope."""

import base64
import hashlib
import json
import secrets
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.error import HTTPError

from cryptography.hazmat.primitives.asymmetric import padding as rsa_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import load_pem_public_key


ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
HTTP_RANDOM_BYTES = 16


class EimHttpError(RuntimeError):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def _config_text(path):
    config = Path(path).resolve()
    raw = config.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise EimHttpError(f"Cannot decode eIM config: {config}")


def configured_http_public_key(path):
    for line in _config_text(path).splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip() == "RSA_PUBLIC_KEY":
            try:
                return load_pem_public_key(bytes.fromhex(value.strip()))
            except (ValueError, TypeError) as error:
                raise EimHttpError("RSA_PUBLIC_KEY is invalid") from error
    raise EimHttpError("RSA_PUBLIC_KEY was not found")


def compact_json(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def fresh_random_string():
    return "".join(secrets.choice(ALPHABET) for _ in range(HTTP_RANDOM_BYTES)).encode(
        "ascii"
    )


def _encrypt_request(plaintext, key):
    padding = 16 - len(plaintext) % 16
    padded = plaintext + bytes([padding]) * padding
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def _decrypt_response(ciphertext, random_string):
    key = hashlib.md5(random_string).digest()
    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    if not padded:
        raise EimHttpError("eIM HTTP response plaintext is empty")
    padding = padded[-1]
    if padding < 1 or padding > 16 or padded[-padding:] != bytes([padding]) * padding:
        raise EimHttpError("eIM HTTP response has invalid PKCS#7 padding")
    return padded[:-padding]


def build_http_form(authentication, business, public_key):
    random_string = fresh_random_string()
    auth_json = compact_json(authentication).encode("utf-8")
    business_json = compact_json(business)
    encrypted_auth = _encrypt_request(auth_json, random_string)
    encrypted_key = public_key.encrypt(random_string, rsa_padding.PKCS1v15())
    fields = {
        "data": base64.b64encode(encrypted_auth).decode("ascii"),
        "sign": base64.b64encode(encrypted_key).decode("ascii"),
        "jsonData": business_json,
        "signature": hashlib.sha256(
            business_json.encode("utf-8") + random_string
        ).hexdigest(),
    }
    return urllib.parse.urlencode(fields).encode("ascii"), random_string


def post_enveloped_json(url, authentication, business, public_key, timeout=30.0):
    body, random_string = build_http_form(authentication, business, public_key)
    request = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "Mozilla/5.0",
            "Accept-Language": "zh-CN,en,*",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status_code = response.status
            raw_response = response.read()
    except HTTPError as error:
        error.read()
        raise EimHttpError(
            f"eIM HTTP request failed with status {error.code}",
            status_code=error.code,
        ) from error
    try:
        envelope = json.loads(raw_response.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise EimHttpError("eIM HTTP response envelope is invalid") from error
    if envelope.get("intRes") != 0:
        raise EimHttpError(
            f"eIM HTTP request was rejected: intRes={envelope.get('intRes')}, "
            f"msgRes={envelope.get('msgRes')!r}",
            status_code=status_code,
        )
    try:
        ciphertext = base64.b64decode(envelope["objRes"], validate=True)
        plaintext = _decrypt_response(ciphertext, random_string)
        payload = json.loads(plaintext.decode("utf-8"))
    except (KeyError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise EimHttpError("eIM HTTP encrypted response is invalid") from error
    return payload
