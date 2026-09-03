"""只读检查外部是否存在可订阅 ehome getNoticeFromIm/msgNotice 的通道。"""

from __future__ import annotations

import json
import subprocess
import sys
import urllib.error
import urllib.request


def _has_remote_debugging() -> tuple[bool, list[int]]:
    command = (
        "Get-CimInstance Win32_Process | "
        "Where-Object {$_.Name -in @('eIM.exe','CefViewWing.exe')} | "
        "Select-Object CommandLine | ConvertTo-Json -Compress"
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
        return False, []
    value = json.loads(result.stdout)
    rows = value if isinstance(value, list) else [value]
    lines = [str(row.get("CommandLine") or "") for row in rows]
    ports = []
    for line in lines:
        marker = "--remote-debugging-port="
        if marker in line:
            try:
                ports.append(int(line.split(marker, 1)[1].split()[0]))
            except (IndexError, ValueError):
                pass
    if not ports:
        ports = [9222, 9223, 9229]
    for port in ports:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=0.6) as response:
                if response.status == 200:
                    return True, ports
        except (urllib.error.URLError, TimeoutError, OSError):
            continue
    return False, ports


def main() -> int:
    remote, ports = _has_remote_debugging()
    result = {
        "event": "getNoticeFromIm/msgNotice",
        "target_sessions": ["authorized_personal", "authorized_group"],
        "external_subscription_attempted": False,
        "captured": False,
        "remote_debugging_available": remote,
        "checked_ports": ports,
        "reason": (
            "未发现外部 CEF 调试端口，无法在当前 eIM 实例的 renderer 上调用 registerJsFunc；"
            "缓存中的 getNoticeFromIm/msgNotice 注册仅能由内嵌页面接收，外部订阅路径未提供。"
        ),
    }
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
