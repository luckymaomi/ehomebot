"""采集一次授权消息发送的 SENDMSG 运行时快照（只读，不自动发送）。"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import time
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history" / "eim").is_dir())
SCRIPT = Path(__file__).with_name("capture_sendmsg_runtime.js")


def _pid(device: frida.core.Device) -> int:
    matches = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(matches) != 1:
        raise RuntimeError(f"需要恰好一个运行中的 eIM.exe，当前为 {len(matches)} 个")
    return int(matches[0].pid)


def _login_state() -> dict[str, object]:
    command = (
        "Get-CimInstance Win32_Process | Where-Object {$_.Name -eq 'eIM.exe'} | "
        "Select-Object -First 1 ProcessId,CommandLine | ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return {"process_query_ok": result.returncode == 0, "eim_running": bool(result.stdout.strip())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=120.0, help="采集窗口秒数，默认 120")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.duration <= 0:
        parser.error("--duration 必须大于零")
    output = (args.output or ROOT / "research-output" / f"sendmsg-runtime-{datetime.now():%Y%m%d-%H%M%S}.json").resolve()
    if ROOT not in output.parents:
        parser.error("输出必须位于 research-output")
    output.parent.mkdir(parents=True, exist_ok=True)
    pid = _pid(frida.get_local_device())
    session = frida.attach(pid)
    script = session.create_script(SCRIPT.read_text(encoding="utf-8"))
    records: list[dict[str, object]] = []
    errors: list[str] = []
    snapshots: list[str] = []
    sequence = 0

    def on_message(message: dict[str, object], data: bytes | None) -> None:
        nonlocal sequence
        if message.get("type") == "error":
            detail = str(message.get("stack") or message)
            errors.append(detail)
            print(json.dumps({"event": "frida_error", "detail": detail}, ensure_ascii=False), flush=True)
            return
        if message.get("type") != "send" or not isinstance(message.get("payload"), dict):
            return
        payload = {str(key): value for key, value in message["payload"].items()}
        if data:
            sequence += 1
            snapshot = output.with_name(f"{output.stem}-{sequence:04d}.bin")
            snapshot.write_bytes(data)
            payload["snapshot_file"] = str(snapshot)
            payload["snapshot_sha256"] = hashlib.sha256(data).hexdigest()
            snapshots.append(str(snapshot))
        records.append(payload)
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), flush=True)

    script.on("message", on_message)
    started = datetime.now().isoformat(timespec="seconds")
    stopped_early = False
    try:
        script.load()
        print(
            json.dumps(
                {"attached_pid": pid, "duration": args.duration, "login": _login_state(), "started_at": started},
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            flush=True,
        )
        try:
            time.sleep(args.duration)
        except KeyboardInterrupt:
            stopped_early = True
            print(json.dumps({"event": "stopped_early"}, ensure_ascii=False), flush=True)
    finally:
        try:
            script.unload()
        finally:
            session.detach()
    result = {
        "status": "ok",
        "attached_pid": pid,
        "started_at": started,
        "duration": args.duration,
        "stopped_early": stopped_early,
        "record_count": len(records),
        "sendmsg_call_count": sum(1 for item in records if item.get("event") == "sendmsg_call"),
        "network_send_count": sum(1 for item in records if item.get("event") == "network_send"),
        "records": records,
        "snapshots": snapshots,
        "errors": errors,
    }
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(output), "record_count": len(records)}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
