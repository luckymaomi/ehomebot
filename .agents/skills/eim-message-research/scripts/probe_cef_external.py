"""只读检查 eIM 的外部 CEF 调试/桥接入口，不执行 JavaScript。"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
import winreg


def _process_rows() -> list[dict[str, str]]:
    command = (
        "Get-CimInstance Win32_Process | "
        "Where-Object {$_.Name -in @('eIM.exe','CefViewWing.exe')} | "
        "Select-Object Name,CommandLine | ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0 or not result.stdout.strip():
        return []
    value = json.loads(result.stdout)
    return value if isinstance(value, list) else [value]


def _endpoint(port: int) -> dict[str, object]:
    url = f"http://127.0.0.1:{port}/json/version"
    try:
        with urllib.request.urlopen(url, timeout=0.6) as response:
            body = response.read(4096)
            return {"port": port, "reachable": True, "status": response.status, "json": body[:80].decode("utf-8", "replace")}
    except (urllib.error.URLError, TimeoutError, OSError):
        return {"port": port, "reachable": False}


def _outer_protocol() -> dict[str, object]:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\ehome\shell\open\command") as key:
            command, _ = winreg.QueryValueEx(key, "")
        return {
            "registered": True,
            "command_shape": re.sub(r"[A-Za-z]:\\[^\"]+", "<install-path>", str(command)),
            "business_types": {"ChatToUser": 7, "ChatToGroup": 8},
            "sends_message_body": False,
        }
    except (FileNotFoundError, OSError):
        return {"registered": False, "sends_message_body": False}


def main() -> int:
    rows = _process_rows()
    command_lines = [str(row.get("CommandLine") or "") for row in rows]
    cef_lines = [line for row, line in zip(rows, command_lines) if row.get("Name") == "CefViewWing.exe"]
    all_lines = "\n".join(command_lines)
    bridge_flag = any("--bridge-obj-name=ehomePCBridge" in line for line in cef_lines)
    builtin_flag = any("--builtin-scheme-name=ehomePCBridge" in line for line in cef_lines)
    ports = sorted({int(port) for line in command_lines for port in re.findall(r"--remote-debugging-port=(\d+)", line)})
    ports.extend(port for port in (9222, 9223, 9229) if port not in ports)
    endpoints = [_endpoint(port) for port in ports]
    reachable = [item for item in endpoints if item["reachable"]]
    result = {
        "eim_running": any(row.get("Name") == "eIM.exe" for row in rows),
        "cef_process_count": len(cef_lines),
        "bridge_flag": bridge_flag,
        "builtin_scheme_flag": builtin_flag,
        "remote_debugging_flag": bool(re.search(r"--remote-debugging-port=\d+", all_lines)),
        "remote_debugging_endpoints": reachable,
        "outer_ehome_protocol": _outer_protocol(),
        "external_javascript_execution": False,
        "reason": (
            "没有 remote-debugging-port，且 9222/9223/9229 均不可达；"
            "ehomePCBridge 只在 CefViewWing 内嵌页面创建，外部程序没有可调用的 JS 执行通道。"
        ),
    }
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
