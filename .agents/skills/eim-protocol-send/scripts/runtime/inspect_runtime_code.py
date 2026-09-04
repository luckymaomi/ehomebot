"""按模块偏移只读反汇编当前 eIM 进程代码，结果写入 research-output。"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history" / "eim").is_dir())
SCRIPT = Path(__file__).with_name("inspect_runtime_code.js")


def _offset(value: str) -> int:
    try:
        parsed = int(value, 0)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"无效偏移：{value}") from error
    if parsed < 0:
        raise argparse.ArgumentTypeError("偏移不能小于零")
    return parsed


def _active_eim(device: frida.core.Device) -> int:
    processes = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(processes) != 1:
        raise RuntimeError(f"需要恰好一个运行中的 eIM.exe，当前为 {len(processes)} 个")
    return int(processes[0].pid)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", default="eIM.exe", help="已加载模块名，默认 eIM.exe")
    parser.add_argument("--offset", action="append", type=_offset, required=True, help="模块内偏移，可重复")
    parser.add_argument("--instruction-limit", type=int, default=512, help="每个入口最多反汇编指令数")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.instruction_limit <= 0 or args.instruction_limit > 4096:
        parser.error("--instruction-limit 必须在 1 到 4096 之间")

    output = (
        args.output
        or ROOT / "research-output" / f"runtime-code-{datetime.now():%Y%m%d-%H%M%S}.json"
    ).resolve()
    research = (ROOT / "research-output").resolve()
    if research not in output.parents:
        parser.error("输出必须位于 research-output")
    output.parent.mkdir(parents=True, exist_ok=True)

    device = frida.get_local_device()
    pid = _active_eim(device)
    source = (
        SCRIPT.read_text(encoding="utf-8")
        .replace("__MODULE_NAME__", json.dumps(args.module))
        .replace("__OFFSETS__", json.dumps(args.offset))
        .replace("__INSTRUCTION_LIMIT__", str(args.instruction_limit))
    )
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
        raise RuntimeError("Frida 代码检查失败：" + "\n".join(errors))
    if len(payloads) != 1:
        raise RuntimeError(f"代码检查返回异常记录数：{len(payloads)}")

    result = {
        "status": "ok",
        "attached_pid": pid,
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "read_only": True,
        "result": payloads[0],
    }
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(output), "region_count": len(args.offset)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
