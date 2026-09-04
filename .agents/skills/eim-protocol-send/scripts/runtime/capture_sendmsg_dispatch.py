"""分层采集 SENDMSG 构造、加密、外帧与 Qt 网络边界，不发送消息。"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "nanhang_history").is_dir())
SCRIPT = Path(__file__).with_name("capture_sendmsg_dispatch.js")


def _research_json(value: str) -> Path:
    path = Path(value).resolve()
    research = (ROOT / "research-output").resolve()
    if research not in path.parents or not path.is_file():
        raise argparse.ArgumentTypeError("输入必须是 research-output 中的 JSON 文件")
    return path


def _builder_entry_offset(analysis: dict[str, object]) -> str:
    result = analysis.get("result")
    callsites = result.get("callsites") if isinstance(result, dict) else None
    if not isinstance(callsites, list) or not callsites:
        raise ValueError("调用点分析缺少 callsites")
    first_candidates: list[str] = []
    for callsite in callsites:
        if not isinstance(callsite, dict):
            continue
        candidates = callsite.get("function_entry_candidates")
        if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
            raise ValueError("调用点分析缺少最近函数入口候选")
        candidate = candidates[0]
        module = candidate.get("module")
        if not isinstance(module, dict) or module.get("name") != "eIM.exe" or not isinstance(module.get("offset"), str):
            raise ValueError("最近函数入口不是 eIM.exe 内部地址")
        first_candidates.append(str(module["offset"]))
    if len(set(first_candidates)) != 1:
        raise ValueError("ParseJson 与 hton 没有共享最近函数入口候选，拒绝采集")
    return first_candidates[0]


def _active_eim(device: frida.core.Device, expected_pid: object) -> int:
    processes = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(processes) != 1:
        raise RuntimeError(f"需要恰好一个运行中的 eIM.exe，当前为 {len(processes)} 个")
    pid = int(processes[0].pid)
    if isinstance(expected_pid, int) and pid != expected_pid:
        raise RuntimeError(f"分析 PID 为 {expected_pid}，当前 eIM.exe PID 为 {pid}；客户端已重启，不能混用地址")
    return pid


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--analysis", required=True, type=_research_json, help="inspect_sendmsg_callsite.py 的输出")
    parser.add_argument("--duration", type=float, default=120.0, help="采集窗口秒数，默认 120")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.duration <= 0:
        parser.error("--duration 必须大于零")

    analysis = json.loads(args.analysis.read_text(encoding="utf-8"))
    builder_entry_offset = _builder_entry_offset(analysis)
    output = (
        args.output
        or ROOT / "research-output" / f"sendmsg-dispatch-{datetime.now():%Y%m%d-%H%M%S}.json"
    ).resolve()
    research = (ROOT / "research-output").resolve()
    if research not in output.parents:
        parser.error("输出必须位于 research-output")
    output.parent.mkdir(parents=True, exist_ok=True)

    device = frida.get_local_device()
    pid = _active_eim(device, analysis.get("attached_pid"))
    source = SCRIPT.read_text(encoding="utf-8").replace(
        "__BUILDER_ENTRY_OFFSET__", json.dumps(builder_entry_offset)
    )
    session = device.attach(pid)
    records: list[dict[str, object]] = []
    errors: list[str] = []
    captures: list[str] = []
    sequence = 0

    def on_message(message: dict[str, object], data: bytes | None) -> None:
        nonlocal sequence
        if message.get("type") == "send" and isinstance(message.get("payload"), dict):
            payload = {str(key): value for key, value in message["payload"].items()}
            if data:
                sequence += 1
                capture = output.with_name(f"{output.stem}-{sequence:04d}.bin")
                capture.write_bytes(data)
                payload["capture_file"] = str(capture)
                payload["capture_size"] = len(data)
                payload["capture_sha256"] = hashlib.sha256(data).hexdigest()
                captures.append(str(capture))
            records.append(payload)
            print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), flush=True)
        elif message.get("type") == "error":
            errors.append(str(message.get("stack") or message))

    script = session.create_script(source)
    script.on("message", on_message)
    started = datetime.now().isoformat(timespec="seconds")
    stopped_early = False
    try:
        script.load()
        print(
            json.dumps(
                {
                    "attached_pid": pid,
                    "builder_entry_offset": builder_entry_offset,
                    "duration": args.duration,
                    "started_at": started,
                },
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
        "status": "ok" if not errors else "error",
        "attached_pid": pid,
        "analysis": str(args.analysis),
        "builder_entry_offset": builder_entry_offset,
        "started_at": started,
        "duration": args.duration,
        "stopped_early": stopped_early,
        "read_only": True,
        "record_count": len(records),
        "sendmsg_call_count": sum(1 for record in records if record.get("event") == "sendmsg_call"),
        "builder_call_count": sum(
            1
            for record in records
            if record.get("event") == "sendmsg_builder" and record.get("phase") == "enter"
        ),
        "dispatcher_call_count": sum(
            1
            for record in records
            if record.get("event") == "sendmsg_dispatcher" and record.get("phase") == "enter"
        ),
        "encrypt_call_count": sum(
            1
            for record in records
            if record.get("event") == "im_encrypt" and record.get("phase") == "enter"
        ),
        "transport_frame_call_count": sum(
            1
            for record in records
            if record.get("event") == "im_transport_frame" and record.get("phase") == "enter"
        ),
        "ipc_send_count": sum(1 for record in records if record.get("event") == "ipc_send"),
        "network_send_count": sum(1 for record in records if record.get("event") == "network_send"),
        "capture_count": len(captures),
        "captures": captures,
        "records": records,
        "errors": errors,
    }
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(output), "record_count": len(records)}, ensure_ascii=False), flush=True)
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
