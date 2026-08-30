"""mitmdump addon for one explicitly enabled, newly encrypted read request.

The addon is disabled unless EIM_READ_ENDPOINT is set. It recovers the latest
authentication object from an offline capture in memory, creates fresh crypto
material, and permits only known history-query routes. Sensitive material is
never written by this script. Never redirect plaintext mode into the repository.
"""

import base64
import hashlib
import json
import os
import secrets
import urllib.parse
import urllib.request
from urllib.error import HTTPError
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding as rsa_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from decrypt_cloud_capture import (
    ALPHABET,
    decode_form,
    match_request_key,
    request_decryption_candidates,
    value_shape,
)


BASE_URL = "https://ehm.csair.com/remote-message-client/message/"
ALLOWED_ENDPOINTS = {
    "getSessionInfoPage",
    "queryMsgSession",
    "queryRoamingDetail",
    "queryRoamingByGroupId",
}
DEFAULT_CONFIG = Path(r"D:\ehome\app\config\config.ini")


def configured_public_key():
    config = DEFAULT_CONFIG.read_text(encoding="utf-8")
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


def encrypt_aes_ecb(plaintext, key):
    padding = 16 - len(plaintext) % 16
    padded = plaintext + bytes([padding]) * padding
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def decrypt_response(value, random_string):
    ciphertext = base64.b64decode(value, validate=True)
    key = hashlib.md5(random_string).digest()
    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    padding = padded[-1]
    if padding < 1 or padding > 16 or padded[-padding:] != bytes([padding]) * padding:
        raise ValueError("invalid response PKCS#7 padding")
    return padded[:-padding]


def rsa_scheme(name):
    if name == "pkcs1v15":
        return rsa_padding.PKCS1v15()
    if name == "oaep-sha1":
        return rsa_padding.OAEP(
            mgf=rsa_padding.MGF1(algorithm=hashes.SHA1()),
            algorithm=hashes.SHA1(),
            label=None,
        )
    if name == "oaep-sha256":
        return rsa_padding.OAEP(
            mgf=rsa_padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        )
    raise ValueError(f"unsupported RSA padding: {name}")


class ReadProbe:
    def __init__(self):
        self.endpoint = os.environ.get("EIM_READ_ENDPOINT", "")
        self.business_json = os.environ.get("EIM_READ_JSON")
        self.reuse_latest = os.environ.get("EIM_REUSE_LATEST_JSON") == "1"
        self.padding_name = os.environ.get("EIM_RSA_PADDING", "pkcs1v15")
        self.show_plaintext = os.environ.get("EIM_SHOW_PLAINTEXT") == "1"
        self.latest_auth = None
        self.latest_business = None
        self.user_agent = "Mozilla/5.0"

    def response(self, flow):
        if not self.endpoint:
            return
        form = decode_form(flow.request.get_text(strict=False) or "")
        required = {"data", "sign", "jsonData", "signature"}
        if not required.issubset(form):
            return
        match = match_request_key(form["jsonData"], form["signature"], 10_000)
        if match is None:
            return
        _index, random_string, _order = match
        candidates = request_decryption_candidates(form["data"], random_string)
        for cipher, plaintext, summary in candidates:
            if cipher == "random.raw/ECB" and summary.get("json"):
                self.latest_auth = json.loads(plaintext)
                self.latest_business = form["jsonData"]
                self.user_agent = flow.request.headers.get("User-Agent", self.user_agent)

    def done(self):
        if not self.endpoint:
            print("EIM_READ_PROBE " + json.dumps({"status": "disabled"}, separators=(",", ":")))
            return
        if self.endpoint not in ALLOWED_ENDPOINTS:
            raise RuntimeError(f"read endpoint is not allowed: {self.endpoint}")
        if self.latest_auth is None:
            raise RuntimeError("no recoverable authentication object found in capture")

        if self.business_json is not None:
            business = json.dumps(
                json.loads(self.business_json), ensure_ascii=False, separators=(",", ":")
            )
        elif self.reuse_latest and self.latest_business is not None:
            business = self.latest_business
        else:
            raise RuntimeError("set EIM_READ_JSON or explicitly enable EIM_REUSE_LATEST_JSON")

        random_string = fresh_random_string()
        auth_json = json.dumps(
            self.latest_auth, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        data = base64.b64encode(encrypt_aes_ecb(auth_json, random_string)).decode("ascii")
        sign = base64.b64encode(
            configured_public_key().encrypt(random_string, rsa_scheme(self.padding_name))
        ).decode("ascii")
        signature = hashlib.sha256(business.encode("utf-8") + random_string).hexdigest()
        body = urllib.parse.urlencode(
            {"data": data, "sign": sign, "jsonData": business, "signature": signature}
        ).encode("ascii")
        request = urllib.request.Request(
            BASE_URL + self.endpoint,
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "User-Agent": self.user_agent,
                "Accept-Language": "zh-CN,zh;q=0.9",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                status = response.status
                raw_response = response.read()
        except HTTPError as error:
            raw_response = error.read()
            result = {
                "status": "http_error",
                "endpoint": self.endpoint,
                "rsa_padding": self.padding_name,
                "http_status": error.code,
                "response_bytes": len(raw_response),
            }
            if self.show_plaintext:
                result["response_text"] = raw_response.decode("utf-8", errors="replace")
            print("EIM_READ_PROBE " + json.dumps(result, ensure_ascii=False, separators=(",", ":")))
            return
        envelope = json.loads(raw_response.decode("utf-8"))

        result = {
            "status": "completed",
            "endpoint": self.endpoint,
            "rsa_padding": self.padding_name,
            "http_status": status,
            "intRes": envelope.get("intRes"),
            "msgRes": envelope.get("msgRes"),
        }
        if envelope.get("objRes"):
            plaintext = decrypt_response(envelope["objRes"], random_string)
            payload = json.loads(plaintext)
            result["response_shape"] = value_shape(payload)
            if self.show_plaintext:
                result["response_plaintext"] = plaintext.decode("utf-8")
        print("EIM_READ_PROBE " + json.dumps(result, ensure_ascii=False, separators=(",", ":")))


addons = [ReadProbe()]
