"""从既有 SENDMSG 采集解析当前进程中的调用点，不读取消息正文。"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "nanhang_history").is_dir())
SCRIPT = Path(__file__).with_name("inspect_sendmsg_callsite.js")


def _capture_path(value: str) -> Path:
    path = Path(value).resolve()
    research = (ROOT / "research-output").resolve()
    if research not in path.parents or not path.is_file():
        raise argparse.ArgumentTypeError("采集文件必须是 research-output 中的 JSON 文件")
    return path


def _callsite_offsets(capture: dict[str, object]) -> list[dict[str, str]]:
    records = capture.get("records")
    if not isinstance(records, list):
        raise ValueError("采集文件缺少 records")
    unique: set[tuple[str, str]] = set()
    for record in records:
        if not isinstance(record, dict) or record.get("event") != "sendmsg_call" or record.get("phase") != "enter":
            continue
        function = record.get("function")
        caller = record.get("caller")
        if not isinstance(function, str) or not isinstance(caller, dict):
            continue
        if caller.get("name") != "eIM.exe" or not isinstance(caller.get("offset"), str):
            continue
        unique.add((function, str(caller["offset"])))
    if not unique:
        raise ValueError("采集文件没有 eIM.exe 的 SENDMSG 调用点")
    return [
        {"function": function, "return_offset": offset}
        for function, offset in sorted(unique, key=lambda item: (int(item[1], 16), item[0]))
    ]


def _active_eim(device: frida.core.Device, expected_pid: object) -> int:
    processes = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(processes) != 1:
        raise RuntimeError(f"需要恰好一个运行中的 eIM.exe，当前为 {len(processes)} 个")
    pid = int(processes[0].pid)
    if isinstance(expected_pid, int) and pid != expected_pid:
        raise RuntimeError(f"采集 PID 为 {expected_pid}，当前 eIM.exe PID 为 {pid}；客户端已重启，不能混用地址")
    return pid


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", required=True, type=_capture_path, help="已有 sendmsg-runtime JSON")
    parser.add_argument("--output", type=Path, help="输出 JSON，默认写入 research-output")
    args = parser.parse_args()

    capture = json.loads(args.capture.read_text(encoding="utf-8"))
    callsites = _callsite_offsets(capture)
    output = (
        args.output
        or ROOT / "research-output" / f"sendmsg-callsite-{datetime.now():%Y%m%d-%H%M%S}.json"
    ).resolve()
    research = (ROOT / "research-output").resolve()
    if research not in output.parents:
        parser.error("输出必须位于 research-output")
    output.parent.mkdir(parents=True, exist_ok=True)

    device = frida.get_local_device()
    pid = _active_eim(device, capture.get("attached_pid"))
    source = SCRIPT.read_text(encoding="utf-8").replace("__CALLSITES__", json.dumps(callsites))
    session = device.attach(pid)
    payloads: list[dict[str, object]] = []
    errors: list[str] = []

    def on_message(message: dict[str, object], _data: bytes | None) -> None:
        if message.get("type") == "send" and isinstance(message.get("payload"), dict):
            payloads.append({str(key): value for key, value in message["payload"].items()})
        elif message.get("type") == "error":
            errors.append(str(message.get("stack") or message))

    script = session.create_script(source)
    script.on("message", on_message)
    try:
        script.load()
    finally:
        try:
            script.unload()
        finally:
            session.detach()
    if errors:
        raise RuntimeError("Frida 调用点解析失败：" + "\n".join(errors))
    if len(payloads) != 1:
        raise RuntimeError(f"调用点解析返回异常记录数：{len(payloads)}")
    result = {
        "status": "ok",
        "attached_pid": pid,
        "capture": str(args.capture),
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "read_only": True,
        "result": payloads[0],
    }
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(output), "callsite_count": len(callsites)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
