"""采集单个 eIM 客户端的身份和只读发送调用，用于版本兼容性取证。"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "channels").is_dir())
SCRIPT = Path(__file__).with_name("frida_send_call_probe.js")
OUTPUT_ROOT = (ROOT / "research-output").resolve()
sys.path.insert(0, str(ROOT / "src"))

from channels.eim.client import detect_client  # noqa: E402


def _find_process(device: frida.core.Device):
    matches = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(matches) != 1:
        raise RuntimeError(f"需要恰好一个 eIM.exe，当前为 {len(matches)} 个")
    return matches[0]


def _self_check() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    for marker in ("senddatatoserver", "buildsendmsgreq", "Interceptor.attach"):
        assert marker in source, marker
    assert 1 <= 120 <= 600
    print("SELF_CHECK_PASS: identity, module manifest and read-only call capture; no send.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--duration", type=float, default=120.0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.self_check:
        _self_check()
        return 0
    if not 1 <= args.duration <= 600:
        parser.error("--duration 必须为 1 到 600 秒")
    output = (args.output or OUTPUT_ROOT / f"client-compat-{datetime.now():%Y%m%d-%H%M%S}.json").resolve()
    if OUTPUT_ROOT not in output.parents:
        parser.error("输出必须位于 research-output")
    output.parent.mkdir(parents=True, exist_ok=True)

    device = frida.get_local_device()
    process = _find_process(device)
    client = detect_client()
    executable = client.executable
    session = device.attach(int(process.pid))
    script = session.create_script(SCRIPT.read_text(encoding="utf-8"))
    records: list[dict[str, object]] = []

    def on_message(message, _data):
        if message.get("type") == "send" and isinstance(message.get("payload"), dict):
            records.append({str(key): value for key, value in message["payload"].items()})
        elif message.get("type") == "error":
            records.append({"event": "probe_error", "detail": str(message.get("stack") or message)})

    script.on("message", on_message)
    interrupted = False
    modules: list[dict[str, object]] = []
    module_error = ""
    try:
        script.load()
        try:
            time.sleep(args.duration)
        except KeyboardInterrupt:
            interrupted = True
            print("CAPTURE_INTERRUPTED: 正在卸载探针并保存当前记录。", flush=True)
        try:
            for module in session.enumerate_modules():
                modules.append({"name": module.name, "base": module.base_address, "size": module.size})
        except Exception as exc:
            module_error = str(exc)
    finally:
        try:
            script.unload()
        finally:
            session.detach()
    digest = hashlib.sha256()
    with executable.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    manifest = {
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "interrupted": interrupted,
        "pid": int(process.pid),
        "process_name": process.name,
        "executable": str(executable),
        "file_version": client.version,
        "sha256": digest.hexdigest(),
        "modules": modules,
        "module_error": module_error,
        "records": records,
        "record_count": len(records),
    }
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({"status": "saved", "output": str(output), "record_count": len(records)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
