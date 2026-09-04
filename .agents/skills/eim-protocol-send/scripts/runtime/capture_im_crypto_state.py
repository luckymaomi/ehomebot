"""只读采集当前 eIM 进程的 IM AES 会话密钥与轮密钥。"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history" / "eim").is_dir())
SCRIPT = Path(__file__).with_name("capture_im_crypto_state.js")


def _active_eim(device: frida.core.Device) -> int:
    processes = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(processes) != 1:
        raise RuntimeError(f"需要恰好一个运行中的 eIM.exe，当前为 {len(processes)} 个")
    return int(processes[0].pid)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = (
        args.output
        or ROOT / "research-output" / f"im-crypto-state-{datetime.now():%Y%m%d-%H%M%S}.json"
    ).resolve()
    research = (ROOT / "research-output").resolve()
    if research not in output.parents:
        parser.error("输出必须位于 research-output")
    output.parent.mkdir(parents=True, exist_ok=True)

    device = frida.get_local_device()
    pid = _active_eim(device)
    session = device.attach(pid)
    records: list[dict[str, object]] = []
    errors: list[str] = []
    captures: list[dict[str, object]] = []
    sequence = 0

    def on_message(message: dict[str, object], data: bytes | None) -> None:
        nonlocal sequence
        if message.get("type") == "send" and isinstance(message.get("payload"), dict):
            payload = {str(key): value for key, value in message["payload"].items()}
            if data is not None:
                sequence += 1
                kind = str(payload.get("capture_kind", "state"))
                capture = output.with_name(f"{output.stem}-{sequence:02d}-{kind}.bin")
                capture.write_bytes(data)
                payload["capture_file"] = str(capture)
                payload["capture_size"] = len(data)
                payload["capture_sha256"] = hashlib.sha256(data).hexdigest()
                captures.append(payload)
            records.append(payload)
        elif message.get("type") == "error":
            errors.append(str(message.get("stack") or message))

    script = session.create_script(SCRIPT.read_text(encoding="utf-8"))
    script.on("message", on_message)
    try:
        script.load()
    finally:
        try:
            script.unload()
        finally:
            session.detach()
    if errors:
        raise RuntimeError("Frida IM 加密状态采集失败：" + "\n".join(errors))
    if len(captures) != 2:
        raise RuntimeError(f"IM 加密状态采集数量异常：{len(captures)}")

    result = {
        "status": "ok",
        "attached_pid": pid,
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "read_only": True,
        "records": records,
        "errors": errors,
    }
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(output), "capture_count": len(captures)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
