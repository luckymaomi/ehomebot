"""Export loaded eIM module images for offline Ghidra analysis into research-output."""

from __future__ import annotations

import argparse
import hashlib
import json
import threading
import time
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "nanhang_history").is_dir())
CHUNK_SIZE = 1024 * 1024


def _pid(device: frida.core.Device) -> int:
    matches = [process for process in device.enumerate_processes() if process.name.lower() == "eim.exe"]
    if len(matches) != 1:
        raise RuntimeError("需要恰好一个运行中的 eIM.exe")
    return int(matches[0].pid)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", action="append", choices=("eIMCommon.dll", "eIMCore.dll"))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "research-output" / "runtime-modules")
    args = parser.parse_args()
    modules = args.module or ["eIMCommon.dll", "eIMCore.dll"]
    output_dir = args.output_dir.resolve()
    if ROOT not in output_dir.parents:
        parser.error("输出目录必须位于 research-output")
    output_dir.mkdir(parents=True, exist_ok=True)

    device = frida.get_local_device()
    session = device.attach(_pid(device))
    handles: dict[str, object] = {}
    hashes: dict[str, object] = {}
    metadata: dict[str, dict[str, object]] = {}
    completed: set[str] = set()
    done = threading.Event()
    source = """
const requested = %s;
const chunkSize = %d;
for (const name of requested) {
  const module = Process.getModuleByName(name);
  const end = module.base.add(module.size);
  send({event: "module", name: module.name, base: module.base.toString(), size: module.size});
  const ranges = Process.enumerateRanges({protection: "r-x", coalesce: true})
    .filter((range) => range.base.compare(module.base) >= 0 && range.base.compare(end) < 0);
  for (const range of ranges) {
    const start = range.base.sub(module.base).toUInt32();
    for (let offset = 0; offset < range.size; offset += chunkSize) {
      const length = Math.min(chunkSize, range.size - offset);
      send({event: "chunk", name: module.name, offset: start + offset, length}, range.base.add(offset).readByteArray(length));
    }
  }
  send({event: "done", name: module.name});
}
""" % (json.dumps(modules), CHUNK_SIZE)
    script = session.create_script(source)

    def on_message(message: dict[str, object], data: bytes | None) -> None:
        if message.get("type") == "error":
            raise RuntimeError(str(message.get("stack") or message))
        payload = message.get("payload")
        if not isinstance(payload, dict):
            return
        event = payload.get("event")
        name = str(payload.get("name", ""))
        if event == "module":
            size = int(payload["size"])
            path = output_dir / (name + ".memory.bin")
            handle = path.open("w+b")
            handle.truncate(size)
            handles[name] = handle
            hashes[name] = hashlib.sha256()
            metadata[name] = {"name": name, "base": payload["base"], "size": size, "path": str(path)}
        elif event == "chunk":
            if not data or name not in handles:
                raise RuntimeError("模块导出数据块不完整")
            handle = handles[name]
            handle.seek(int(payload["offset"]))
            handle.write(data)
            hashes[name].update(data)
        elif event == "done" and name in metadata:
            metadata[name]["executable_sha256"] = hashes[name].hexdigest()
            completed.add(name)
            if set(modules).issubset(completed):
                done.set()

    try:
        script.on("message", on_message)
        script.load()
        if not done.wait(60):
            raise RuntimeError("等待运行时模块导出超时")
    finally:
        for handle in handles.values():
            handle.close()
        script.unload()
        session.detach()
    report = output_dir / "modules.json"
    report.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(report), "modules": metadata}, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
