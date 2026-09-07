from __future__ import annotations

import base64
import binascii
import json
import re
import subprocess
import hashlib
from dataclasses import dataclass
from pathlib import Path

from channels.eim.errors import EimUnavailableError


SUPPORTED_CLIENT_VERSION = "8.16.020"


@dataclass(frozen=True, slots=True)
class EimClient:
    pid: int
    executable: Path
    version: str
    started_at: str = ""
    window_title: str = ""

    @property
    def logged_in(self) -> bool:
        return _looks_logged_in(self.window_title)

    @property
    def session_id(self) -> str:
        """Stable identifier for this EIM process lifetime."""
        source = f"{self.pid}:{self.started_at}".encode("utf-8")
        return hashlib.sha256(source).hexdigest()[:24]


def detect_client() -> EimClient:
    """Resolve the single running eIM process without claiming login state."""
    command = (
        "$items=@(Get-Process -Name eIM -ErrorAction SilentlyContinue);"
        "if($items.Count -ne 1){exit 2};"
        "$p=$items[0];"
        "$file=Get-Item -LiteralPath $p.Path;"
        "$value=[ordered]@{pid=$p.Id;path=$p.Path;version=$file.VersionInfo.FileVersion;"
        "started_at=$p.StartTime.ToUniversalTime().ToString('o');window_title=[string]$p.MainWindowTitle};"
        "$json=$value|ConvertTo-Json -Compress;"
        "[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json))"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        encoding="ascii",
        errors="replace",
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise EimUnavailableError("南航 E 家客户端未运行或进程不唯一")
    try:
        payload = json.loads(base64.b64decode(result.stdout.strip(), validate=True).decode("utf-8"))
        pid = int(payload["pid"])
        executable = Path(payload["path"]).resolve()
        version = str(payload.get("version") or "")
    except (binascii.Error, KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("无法读取南航 E 家运行状态") from exc
    if pid < 1 or not executable.is_file():
        raise RuntimeError("南航 E 家程序路径无效")
    return EimClient(
        pid,
        executable,
        version,
        str(payload.get("started_at") or ""),
        str(payload.get("window_title") or ""),
    )


def require_client_session(client: EimClient) -> EimClient:
    """Require a running process that is not on the explicit login screen."""
    if not client.logged_in:
        title = client.window_title.strip() or "未知窗口"
        raise EimUnavailableError(f"当前未登录南航 E 家（窗口：{title}）")
    return client


def active_client() -> EimClient:
    """Resolve the single running eIM process and require its active session."""
    return require_client_session(detect_client())


def _looks_logged_in(window_title: str) -> bool:
    normalized = re.sub(r"\s+", "", str(window_title or "")).lower()
    if "登录" in normalized or "login" in normalized:
        return False
    return True


def installed_config_path() -> Path:
    config = active_client().executable.parent / "config" / "config.ini"
    if not config.is_file():
        raise RuntimeError(f"找不到南航 E 家配置文件：{config}")
    return config


def supports_client_version(actual: str, expected: str = SUPPORTED_CLIENT_VERSION) -> bool:
    return _version_parts(actual)[:3] == _version_parts(expected)[:3]


def _version_parts(value: str) -> tuple[int, ...]:
    return tuple(int(item) for item in re.findall(r"\d+", str(value)))
