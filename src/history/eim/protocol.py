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
TEXT_HEADER = bytes(10)
ATTACHMENT_HEADER_BYTES = 346
FILE_NAME_OFFSET = 4
FILE_TOKEN_OFFSET = 305
FILE_TOKEN_BYTES = 28


def _compact_json(value: dict[str, object]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _decode_raw_content(record: dict) -> bytes | None:
    try:
        return base64.b64decode(record.get("aszMsgContent", ""), validate=True)
    except (ValueError, TypeError):
        return None


def _decode_utf8(value: bytes) -> str | None:
    try:
        return value.rstrip(b"\0").decode("utf-8")
    except UnicodeDecodeError:
        return None


def _attachment_metadata(raw: bytes) -> dict[str, object] | None:
    if len(raw) < ATTACHMENT_HEADER_BYTES or raw[333:346] != bytes(13):
        return None
    try:
        file_name = raw[FILE_NAME_OFFSET:FILE_TOKEN_OFFSET].split(b"\0", 1)[0].decode("utf-8")
        file_token = raw[FILE_TOKEN_OFFSET:FILE_TOKEN_OFFSET + FILE_TOKEN_BYTES].decode("ascii")
    except UnicodeDecodeError:
        return None
    if not file_name or not file_token or "\0" in file_token:
        return None
    return {
        "file_name": file_name,
        "file_token": file_token,
        "header_value": int.from_bytes(raw[:4], "big"),
    }


def decode_message_text(record: dict, source_record: dict | None = None) -> str:
    try:
        message_type = int(record.get("cmsgType"))
    except (TypeError, ValueError):
        return ""
    if message_type == 50:
        source_message_id = str(record.get("dwSrcMsgId") or "")
        if not source_message_id or source_message_id == "0":
            return ""
        value: dict[str, object] = {
            "type": "recall",
            "source_message_id": source_message_id,
        }
        if source_record is not None:
            source_text = decode_message_text(source_record)
            source_sender_id = str(source_record.get("dwSrcUserId") or "")
            if source_sender_id:
                value["source_sender_id"] = source_sender_id
            value["source_message_type"] = source_record.get("cmsgType", "")
            value["source_text"] = source_text
        return _compact_json(value)

    raw = _decode_raw_content(record)
    if raw is None:
        return ""
    if message_type == 0:
        if not raw.startswith(TEXT_HEADER):
            return ""
        return _decode_utf8(raw[len(TEXT_HEADER):]) or ""

    metadata = _attachment_metadata(raw)
    if metadata is None:
        return ""
    common = {
        "file_name": metadata["file_name"],
        "file_token": metadata["file_token"],
    }
    if message_type == 1:
        return _compact_json({
            "type": "image",
            **common,
            "file_size": metadata["header_value"],
        })
    if message_type == 2:
        return _compact_json({
            "type": "voice",
            **common,
            "duration_seconds": metadata["header_value"],
        })
    if message_type == 4:
        return _compact_json({
            "type": "video",
            **common,
            "file_size": metadata["header_value"],
        })
    if message_type == 61:
        tail = raw[ATTACHMENT_HEADER_BYTES:]
        if len(tail) < len(TEXT_HEADER) + 1 or not tail.startswith(TEXT_HEADER):
            return ""
        reply_text = _decode_utf8(tail[len(TEXT_HEADER) + 1:])
        if reply_text is None:
            return ""
        return _compact_json({
            "type": "quote",
            **common,
            "file_size": metadata["header_value"],
            "reply_text": reply_text,
        })
    if message_type == 64:
        tail = _decode_utf8(raw[ATTACHMENT_HEADER_BYTES:])
        if tail is None:
            return ""
        try:
            summary = json.loads(tail)
        except json.JSONDecodeError:
            return ""
        if not isinstance(summary, dict) or not isinstance(summary.get("simple"), str) or not isinstance(summary.get("title"), str):
            return ""
        return _compact_json({
            "type": "combined_forward",
            **common,
            "file_size": metadata["header_value"],
            "title": summary["title"],
            "summary": summary["simple"],
        })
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
