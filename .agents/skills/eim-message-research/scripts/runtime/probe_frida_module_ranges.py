"""List executable runtime pages for selected eIM modules without reading their contents."""

from __future__ import annotations

import json
import time

import frida


def main() -> int:
    device = frida.get_local_device()
    processes = [process for process in device.enumerate_processes() if process.name.lower() == "eim.exe"]
    if len(processes) != 1:
        raise RuntimeError("需要恰好一个运行中的 eIM.exe")
    session = device.attach(processes[0].pid)
    source = """
const names = ["eIMCommon.dll", "eIMCore.dll"];
for (const name of names) {
  const module = Process.getModuleByName(name);
  const end = module.base.add(module.size);
  const ranges = Process.enumerateRanges({protection: "r-x", coalesce: true})
    .filter((range) => range.base.compare(module.base) >= 0 && range.base.compare(end) < 0)
    .map((range) => ({base: range.base.toString(), size: range.size, protection: range.protection}));
  send({event: "module_ranges", name: module.name, base: module.base.toString(), size: module.size, ranges});
}
"""
    script = session.create_script(source)
    try:
        script.on("message", lambda message, _data: print(json.dumps(message.get("payload"), ensure_ascii=False)))
        script.load()
        time.sleep(0.5)
    finally:
        script.unload()
        session.detach()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
