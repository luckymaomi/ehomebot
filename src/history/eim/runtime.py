from __future__ import annotations

import base64
import binascii
import json
import subprocess
from pathlib import Path

from .errors import LoggedOutError


def active_eim() -> dict[str, object]:
    command = (
        "$t=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('55m75b2V'));"
        "$p=Get-Process -Name eIM -ErrorAction SilentlyContinue|Select-Object -First 1;"
        "if(-not $p -or $p.MainWindowTitle.Contains($t)){exit 2};"
        "$v=[ordered]@{pid=$p.Id;path=$p.Path};$j=$v|ConvertTo-Json -Compress;"
        "[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($j))"
    )
    result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command], capture_output=True,
                            text=True, encoding="ascii", errors="replace", check=False,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise LoggedOutError()
    try:
        payload = json.loads(base64.b64decode(result.stdout.strip(), validate=True).decode("utf-8"))
        pid = int(payload["pid"])
        executable = Path(payload["path"]).resolve()
    except (binascii.Error, KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("无法读取 E 家运行态") from exc
    if pid < 1 or not executable.is_file():
        raise RuntimeError("E 家程序路径无效")
    return {"pid": pid, "executable": executable}


def configured_path() -> Path:
    executable = Path(active_eim()["executable"])
    config = executable.parent / "config" / "config.ini"
    if not config.is_file():
        raise RuntimeError(f"找不到 E 家配置文件：{config}")
    return config
