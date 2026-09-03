"""Attach a redacted Frida probe to eIM and record live transport events.

The probe is intended for a human-assisted login/session sample. It records
only event direction, native entry point, frame length, a short prefix hash,
and a timestamp. It never prints or persists payload bytes, credentials,
account identifiers, session identifiers, or message text.
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(
    parent
    for parent in Path(__file__).resolve().parents
    if (parent / "src" / "nanhang_history").is_dir()
)
DEFAULT_OUTPUT_DIR = ROOT / "research-output"
PROBE = Path(__file__).with_name("realtime_ws_probe.js")


def find_eim(device: frida.core.Device, *, wait_seconds: float = 120.0) -> int:
    """Find the single client process, allowing the client to start after us."""
    deadline = time.monotonic() + wait_seconds
    announced = False
    while True:
        matches = [
            process
            for process in device.enumerate_processes()
            if process.name.lower() == "eim.exe"
        ]
        if len(matches) == 1:
            return int(matches[0].pid)
        if len(matches) > 1:
            raise RuntimeError(f"需要恰好一个 eIM.exe 进程，当前发现 {len(matches)} 个")
        if not announced:
            print("等待 eIM.exe 进程；请启动客户端并保持在未登录界面。", flush=True)
            announced = True
        if time.monotonic() >= deadline:
            raise RuntimeError("等待 eIM.exe 超时；请先启动客户端后重试")
        time.sleep(1.0)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, help="指定 eIM.exe PID；默认自动发现")
    parser.add_argument("--output", type=Path, help="脱敏事件 NDJSON 输出路径")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    device = frida.get_local_device()
    pid = args.pid or find_eim(device)
    output = (args.output or DEFAULT_OUTPUT_DIR / f"realtime-events-{datetime.now():%Y%m%d-%H%M%S}.ndjson").resolve()
    if output == ROOT or ROOT not in output.parents:
        raise SystemExit("输出文件必须位于仓库 research-output 或其子目录")
    output.parent.mkdir(parents=True, exist_ok=True)
    session = device.attach(pid)
    script = session.create_script(PROBE.read_text(encoding="utf-8"))
    stop_event = threading.Event()

    try:
        with output.open("x", encoding="utf-8", newline="\n") as stream:
            def on_message(message: dict[str, object], _data: bytes | None) -> None:
                if message.get("type") != "send":
                    return
                payload = message.get("payload")
                if not isinstance(payload, dict):
                    return
                record = {str(key): value for key, value in payload.items()}
                line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
                stream.write(line + "\n")
                stream.flush()
                print(line, flush=True)

            script.on("message", on_message)
            script.load()
            print(f"attached_pid={pid}", flush=True)
            print(f"events={output}", flush=True)
            print("请保持 eIM 未登录；探针已挂载后再登录。", flush=True)
            print("登录后依次发送：陈明旺（私聊）一条、杂多（群聊）一条、刘玉琨（私聊）一条。", flush=True)
            print("再让刘玉琨向你发送一条消息；完成后按 Ctrl+C。", flush=True)
            try:
                while not stop_event.wait(1.0):
                    pass
            except KeyboardInterrupt:
                pass
    finally:
        try:
            script.unload()
        except Exception:
            pass
        session.detach()
    print("stopped", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("stopped", flush=True)
