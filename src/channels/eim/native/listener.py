"""持续监听 eIM 进程内的个人与群聊收发消息。"""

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
    if (parent / "src" / "history" / "eim").is_dir()
)
RESEARCH_OUTPUT = (ROOT / "research-output").resolve()
SCRIPT = Path(__file__).with_name("listener.js")


def find_eim(device: frida.core.Device, *, wait_seconds: float) -> int:
    """等待并确认当前只有一个 eIM.exe，避免把挂点装到错误进程。"""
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
            print("等待 eIM.exe 进程；请启动客户端并保持在登录界面。", flush=True)
            announced = True
        if time.monotonic() >= deadline:
            raise RuntimeError("等待 eIM.exe 超时；请先启动客户端后重试")
        time.sleep(1.0)


def resolve_pid(device: frida.core.Device, requested_pid: int | None, *, wait_seconds: float) -> int:
    if requested_pid is None:
        return find_eim(device, wait_seconds=wait_seconds)
    matches = [
        process
        for process in device.enumerate_processes()
        if int(process.pid) == requested_pid and process.name.lower() == "eim.exe"
    ]
    if not matches:
        raise RuntimeError(f"指定 PID {requested_pid} 不是当前 eIM.exe 进程")
    return requested_pid


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, help="指定 eIM.exe PID；默认自动发现")
    parser.add_argument(
        "--wait-seconds",
        type=float,
        default=120.0,
        help="自动发现 eIM.exe 的最长等待秒数，默认 120",
    )
    parser.add_argument("--output", type=Path, help="NDJSON 输出路径；必须位于 research-output")
    return parser.parse_args()


def ensure_output(path: Path) -> Path:
    resolved = path.resolve()
    if RESEARCH_OUTPUT not in resolved.parents:
        raise ValueError("输出文件必须位于 research-output 或其子目录")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def main() -> int:
    args = parse_args()
    if args.wait_seconds <= 0:
        raise SystemExit("--wait-seconds 必须大于零")
    output = ensure_output(
        args.output
        or RESEARCH_OUTPUT / f"realtime-messages-{datetime.now():%Y%m%d-%H%M%S}.ndjson"
    )

    device = frida.get_local_device()
    pid = resolve_pid(device, args.pid, wait_seconds=args.wait_seconds)
    session = device.attach(pid)
    script = session.create_script(SCRIPT.read_text(encoding="utf-8"))
    stop_event = threading.Event()
    records: list[dict[str, object]] = []
    errors: list[str] = []

    def on_message(message: dict[str, object], _data: bytes | None) -> None:
        if message.get("type") == "error":
            detail = str(message.get("stack") or message)
            errors.append(detail)
            print(json.dumps({"event": "frida_error", "detail": detail}, ensure_ascii=False), flush=True)
            return
        if message.get("type") != "send" or not isinstance(message.get("payload"), dict):
            return
        payload = {str(key): value for key, value in message["payload"].items()}
        records.append(payload)
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        stream.write(line + "\n")
        stream.flush()
        print(line, flush=True)

    started = datetime.now().isoformat(timespec="seconds")
    stopped_early = False
    try:
        with output.open("x", encoding="utf-8", newline="\n") as stream:
            script.on("message", on_message)
            script.load()
            print(
                json.dumps(
                    {
                        "event": "listener_started",
                        "attached_pid": pid,
                        "started_at": started,
                        "output": str(output),
                        "hooks": ["eIMCommon.dll!MSGNOTICE::ntoh", "eIMCommon.dll!SENDMSG::ParseJson"],
                        "scope": ["all_personal", "all_group", "operator_commands", "automation_delivery"],
                        "structure_offsets": {
                            "inbound": {
                                "session_type": "0x2e",
                                "session_id": "0x12[20] for group, 0x00 senderID for inbound personal",
                                "sender_id": "0x00",
                                "receiver_id": "0x04",
                                "message_id": "0x26[8]",
                                "message_length": "0x45",
                                "body": "0x4f[0x708 max]",
                            },
                            "outbound": {
                                "session_type": "0x2a",
                                "session_id": "0x0e[20] for group, 0x0a receiverID for outbound personal",
                                "sender_id": "0x00",
                                "receiver_id": "0x0a",
                                "message_id": "0x22[8]",
                                "message_length": "0x3c",
                                "body": "0x3e[0x708 max]",
                            },
                        },
                        "layout_status": "confirmed_msgnotice_and_sendmsg_layouts",
                        "read_only": True,
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                flush=True,
            )
            print("消息监听运行中；完成后按 Ctrl+C。", flush=True)
            try:
                while not stop_event.wait(1.0):
                    pass
            except KeyboardInterrupt:
                stopped_early = True
                print(json.dumps({"event": "stopped_early"}, ensure_ascii=False), flush=True)
    finally:
        try:
            script.unload()
        except Exception:
            pass
        try:
            session.detach()
        except Exception:
            pass

    print(
        json.dumps(
            {
                "event": "listener_stopped",
                "attached_pid": pid,
                "stopped_early": stopped_early,
                "inbound_message_count": sum(1 for item in records if item.get("event") == "inbound_message"),
                "outbound_message_count": sum(1 for item in records if item.get("event") == "outbound_message"),
                "record_count": len(records),
                "frida_error_count": len(errors),
                "output": str(output),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        flush=True,
    )
    return 0 if not errors else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("stopped", flush=True)
