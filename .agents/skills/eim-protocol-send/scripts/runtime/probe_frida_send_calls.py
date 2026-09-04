"""Attach a non-mutating Frida probe for native eIM send call discovery."""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history" / "eim").is_dir())
SCRIPT = Path(__file__).with_name("frida_send_call_probe.js")


def _eim_pid(device: frida.core.Device) -> int:
    matches = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(matches) != 1:
        raise RuntimeError("需要恰好一个运行中的 eIM.exe")
    return int(matches[0].pid)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=20.0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.duration <= 0:
        parser.error("--duration 必须大于零")
    output = (args.output or ROOT / "research-output" / f"frida-send-calls-{datetime.now():%Y%m%d-%H%M%S}.jsonl").resolve()
    if ROOT not in output.parents:
        parser.error("输出必须位于 research-output")
    output.parent.mkdir(parents=True, exist_ok=True)

    device = frida.get_local_device()
    pid = _eim_pid(device)
    session = device.attach(pid)
    script = session.create_script(SCRIPT.read_text(encoding="utf-8"))
    records: list[dict[str, object]] = []

    def on_message(message: dict[str, object], _data: bytes | None) -> None:
        if message.get("type") == "send" and isinstance(message.get("payload"), dict):
            payload = {str(key): value for key, value in message["payload"].items()}
            records.append(payload)
            print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), flush=True)
        elif message.get("type") == "error":
            raise RuntimeError(str(message.get("stack") or message))

    script.on("message", on_message)
    try:
        script.load()
        print(json.dumps({"attached_pid": pid, "duration": args.duration}, ensure_ascii=False), flush=True)
        time.sleep(args.duration)
    finally:
        try:
            script.unload()
        finally:
            session.detach()
    output.write_text("\n".join(json.dumps(item, ensure_ascii=False) for item in records) + ("\n" if records else ""), encoding="utf-8")
    print(json.dumps({"output": str(output), "record_count": len(records)}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
