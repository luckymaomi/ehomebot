"""Resolve the currently logged-in eIM process without exposing account data."""

import base64
import binascii
import json
import subprocess
from pathlib import Path


LOGOUT_MESSAGE = base64.b64decode(
    "5qOA5rWL5Yiw6YCA5Ye655m75b2V77yM5bey5YGc5q2i"
).decode("utf-8")


class EimRuntimeError(RuntimeError):
    pass


def logged_in_eim():
    command = (
        "$t=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('55m75b2V'));"
        "$p=Get-Process -Name eIM -ErrorAction SilentlyContinue|Select-Object -First 1;"
        "if(-not $p -or $p.MainWindowTitle.Contains($t)){exit 2};"
        "$v=[ordered]@{pid=$p.Id;path=$p.Path;"
        "started_at=$p.StartTime.ToUniversalTime().ToString('o')};"
        "$j=$v|ConvertTo-Json -Compress;"
        "[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($j))"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", command],
        check=False,
        capture_output=True,
        text=True,
        encoding="ascii",
        errors="replace",
    )
    if result.returncode:
        print(LOGOUT_MESSAGE)
        raise SystemExit(2)
    try:
        payload = base64.b64decode(result.stdout.strip(), validate=True)
        runtime = json.loads(payload.decode("utf-8"))
        executable = Path(runtime["path"]).resolve()
        pid = int(runtime["pid"])
        started_at = str(runtime["started_at"])
    except (
        binascii.Error,
        KeyError,
        TypeError,
        ValueError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as error:
        raise EimRuntimeError("Cannot resolve the active eIM process") from error
    if pid < 1 or not executable.is_file():
        raise EimRuntimeError("The active eIM executable path is invalid")
    return {"pid": pid, "executable": executable, "started_at": started_at}


def configured_path(path=None):
    config = (
        Path(path).resolve()
        if path
        else logged_in_eim()["executable"].parent / "config" / "config.ini"
    )
    if not config.is_file():
        raise EimRuntimeError(f"eIM config was not found: {config}")
    return config
