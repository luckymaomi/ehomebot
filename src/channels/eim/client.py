from __future__ import annotations

import base64
import binascii
import json
import re
import subprocess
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


def active_client() -> EimClient:
    command = (
        "$login=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('55m75b2V'));"
        "$items=@(Get-Process -Name eIM -ErrorAction SilentlyContinue);"
        "if($items.Count -ne 1){exit 2};"
        "$p=$items[0];if($p.MainWindowTitle.Contains($login)){exit 3};"
        "$file=Get-Item -LiteralPath $p.Path;"
        "$value=[ordered]@{pid=$p.Id;path=$p.Path;version=$file.VersionInfo.FileVersion;started_at=$p.StartTime.ToUniversalTime().ToString('o')};"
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
        raise EimUnavailableError("南航 E 家尚未登录")
    try:
        payload = json.loads(base64.b64decode(result.stdout.strip(), validate=True).decode("utf-8"))
        pid = int(payload["pid"])
        executable = Path(payload["path"]).resolve()
        version = str(payload.get("version") or "")
    except (binascii.Error, KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("无法读取南航 E 家运行状态") from exc
    if pid < 1 or not executable.is_file():
        raise RuntimeError("南航 E 家程序路径无效")
    return EimClient(pid, executable, version, str(payload.get("started_at") or ""))


def installed_config_path() -> Path:
    config = active_client().executable.parent / "config" / "config.ini"
    if not config.is_file():
        raise RuntimeError(f"找不到南航 E 家配置文件：{config}")
    return config


def supports_client_version(actual: str, expected: str = SUPPORTED_CLIENT_VERSION) -> bool:
    return _version_parts(actual)[:3] == _version_parts(expected)[:3]


def _version_parts(value: str) -> tuple[int, ...]:
    return tuple(int(item) for item in re.findall(r"\d+", str(value)))
