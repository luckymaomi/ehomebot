from __future__ import annotations

import base64
import hashlib
import json
import secrets
import urllib.parse
import urllib.request
from urllib.error import HTTPError, URLError

from cryptography.hazmat.primitives.asymmetric import padding as rsa_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from .errors import AuthenticationExpiredError, HistoryError
from channels.eim.client import installed_config_path

BASE_URL = "https://ehm.csair.com/remote-message-client/message/"
ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def decode_message_text(record: dict) -> str:
    try:
        raw = base64.b64decode(record.get("aszMsgContent", ""), validate=True)
    except (ValueError, TypeError):
        return ""
    if record.get("cmsgType") not in (0, 50) or not raw.startswith(bytes(10)):
        return ""
    try:
        return raw[10:].rstrip(b"\0").decode("utf-8")
    except UnicodeDecodeError:
        return ""


def _public_key():
    for line in installed_config_path().read_text(encoding="utf-8").splitlines():
        if line.startswith("RSA_PUBLIC_KEY"):
            return load_pem_public_key(bytes.fromhex(line.split("=", 1)[1].strip()))
    raise HistoryError("capture_unavailable", "配置中缺少云端公钥")


def _encrypt(value: bytes, key: bytes) -> bytes:
    padding = 16 - len(value) % 16
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return encryptor.update(value + bytes([padding]) * padding) + encryptor.finalize()


def _decrypt(value: str, key: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(hashlib.md5(key).digest()), modes.ECB()).decryptor()
    raw = decryptor.update(base64.b64decode(value, validate=True)) + decryptor.finalize()
    padding = raw[-1]
    if not 1 <= padding <= 16 or raw[-padding:] != bytes([padding]) * padding:
        raise HistoryError("response_contract_changed", "云端响应解密失败")
    return raw[:-padding]


class CloudClient:
    def __init__(self, authentication: dict, opener=None):
        self.authentication = authentication
        self.opener = opener or urllib.request.urlopen
        self.public_key = _public_key()

    def post(self, endpoint: str, payload: dict, stop=None) -> dict | list:
        if stop and stop.is_set():
            raise InterruptedError
        business = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        random_string = "".join(secrets.choice(ALPHABET) for _ in range(16)).encode("ascii")
        form = {
            "data": base64.b64encode(_encrypt(json.dumps(self.authentication, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), random_string)).decode("ascii"),
            "sign": base64.b64encode(self.public_key.encrypt(random_string, rsa_padding.PKCS1v15())).decode("ascii"),
            "jsonData": business,
            "signature": hashlib.sha256(business.encode("utf-8") + random_string).hexdigest(),
        }
        request = urllib.request.Request(BASE_URL + endpoint, data=urllib.parse.urlencode(form).encode("ascii"),
                                         headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "Mozilla/5.0"}, method="POST")
        try:
            with self.opener(request, timeout=30) as response:
                if response.status == 401:
                    raise AuthenticationExpiredError("云端历史请求返回 HTTP 401")
                envelope = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code == 401:
                raise AuthenticationExpiredError("云端历史请求返回 HTTP 401") from exc
            raise HistoryError("network_error", f"云端请求 HTTP {exc.code}") from exc
        except (URLError, TimeoutError) as exc:
            raise HistoryError("network_error", "云端网络不可用") from exc
        if envelope.get("intRes") != 0:
            message = " ".join(str(envelope.get("msgRes") or "业务请求失败").split())[:300]
            if _is_device_auth_mismatch(message):
                raise AuthenticationExpiredError(
                    f"云端历史认证已绑定其他设备：{message}"
                )
            raise HistoryError("business_error", f"云端返回 intRes={envelope.get('intRes')}: {message}")
        if not envelope.get("objRes"):
            raise HistoryError("response_contract_changed", "云端响应缺少 objRes")
        try:
            return json.loads(_decrypt(envelope["objRes"], random_string).decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise HistoryError("response_contract_changed", "云端响应格式变化") from exc


def _is_device_auth_mismatch(message: str) -> bool:
    normalized = str(message or "").lower().replace(" ", "")
    return "deviceid" in normalized and ("匹配不成功" in message or "设备已经变更" in message or "mismatch" in normalized)
