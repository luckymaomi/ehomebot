from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True, slots=True)
class AccountWorkspace:
    account_id: str
    account_name: str
    root: Path

    @property
    def profile_path(self) -> Path:
        return self.root / "profile.json"

    @property
    def allowlist_path(self) -> Path:
        return self.root / "allowlist.toml"

    @property
    def database_path(self) -> Path:
        return self.root / "runtime.sqlite3"

    @property
    def cloud_authentication_path(self, session_id: str) -> Path:
        value = re.sub(r"[^A-Za-z0-9._-]", "_", str(session_id).strip())
        if not value:
            raise ValueError("E 家客户端会话 ID 无效")
        return self.root / "sessions" / value / "cloud-authentication.json"

    @property
    def exports_path(self) -> Path:
        return self.root / "exports"


class AccountStore:
    """Owns durable account binding facts beneath the local application home."""

    def __init__(self, home: str | Path = ".ehomebot"):
        self.home = Path(home)

    def bind(self, account_id: str | int, account_name: str, *, client_version: str) -> AccountWorkspace:
        identifier = str(account_id).strip()
        if not identifier or not re.fullmatch(r"[A-Za-z0-9._-]+", identifier):
            raise ValueError("E 家账号 ID 无效")
        workspace = AccountWorkspace(identifier, str(account_name).strip(), self.home / "accounts" / identifier)
        workspace.root.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": "1.0",
            "account_id": workspace.account_id,
            "account_name": workspace.account_name,
            "client_version": str(client_version),
            "bound_at": datetime.now(timezone.utc).isoformat(),
        }
        _write_json_atomic(workspace.profile_path, payload)
        return workspace


def _write_json_atomic(path: Path, payload: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
