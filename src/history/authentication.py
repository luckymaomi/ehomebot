from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Callable, Mapping

from history.eim.capture import AuthCapture
from history.eim.errors import HistoryError


REQUIRED_FIELDS = ("deviceId", "ssotoken", "type", "username")


@dataclass(frozen=True, slots=True)
class AuthenticationResult:
    authentication: Mapping[str, str]
    captured: bool


class CloudAuthenticationStore:
    def __init__(self, path: str | Path, workspace_id: str):
        self.path = Path(path)
        self.workspace_id = str(workspace_id)

    def load(self) -> dict[str, str] | None:
        if not self.path.is_file():
            return None
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HistoryError("authentication_file_invalid", "历史认证文件无法读取") from exc
        return self._validate(payload)

    def save(self, authentication: Mapping[str, object]) -> dict[str, str]:
        payload = self._validate(authentication)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=self.path.name + ".", dir=self.path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return payload

    def _validate(self, value: object) -> dict[str, str]:
        if not isinstance(value, Mapping):
            raise HistoryError("authentication_file_invalid", "历史认证必须是对象")
        payload = {field: str(value.get(field) or "").strip() for field in REQUIRED_FIELDS}
        if any(not payload[field] for field in REQUIRED_FIELDS):
            raise HistoryError("authentication_file_invalid", "历史认证缺少必要字段")
        if payload["username"] != self.workspace_id:
            raise HistoryError("account_changed", "历史认证与当前工作区账号不一致")
        return payload


class CloudAuthenticationService:
    def __init__(
        self,
        store: CloudAuthenticationStore,
        *,
        capture_factory: Callable[[Path], AuthCapture] = AuthCapture,
        capture_root: str | Path | None = None,
    ):
        self.store = store
        self.capture_factory = capture_factory
        self.capture_root = Path(capture_root) if capture_root is not None else store.path.parent / "capture"

    def acquire(self, stop: Event | None = None, *, force: bool = False) -> AuthenticationResult:
        existing = None if force else self.store.load()
        if existing is not None:
            return AuthenticationResult(existing, False)
        stop_event = stop or Event()
        capture = self.capture_factory(self.capture_root)
        try:
            capture.start()
            result = capture.wait(stop_event)
            authentication = result.get("authentication") if isinstance(result, dict) else None
            if result.get("status") != "captured" or not isinstance(authentication, Mapping):
                if stop_event.is_set() or result.get("status") == "stopped":
                    raise InterruptedError("历史认证捕获已停止")
                raise HistoryError("auth_not_captured", "未捕获到有效历史认证")
            return AuthenticationResult(self.store.save(authentication), True)
        finally:
            capture.stop()
