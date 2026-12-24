"""只读确认 8.17.010 dispatcher 候选的实际调用命令和线程。"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "channels").is_dir())
OUTPUT_ROOT = (ROOT / "research-output").resolve()
DISPATCHER_OFFSET = 0x359970

SOURCE = r"""
'use strict';
const eim = Process.getModuleByName('eIM.exe');
const entry = eim.base.add(0x359970);
const expected = [0x55, 0x8d, 0xac, 0x24];
for (let i = 0; i < expected.length; i++) {
  if (entry.add(i).readU8() !== expected[i]) throw new Error(`dispatcher candidate signature mismatch at ${entry}`);
}
function stackArg(context, index) { return context.esp.add(4 + index * 4).readU32(); }
Interceptor.attach(entry, {
  onEnter() {
    send({event: 'dispatcher_call', command: stackArg(this.context, 0), json_pointer: this.context.esp.add(8).readPointer().toString(),
      dispatcher_this: this.context.ecx.toString(), thread_id: Process.getCurrentThreadId(),
      return_address: this.returnAddress.toString(), at: new Date().toISOString()});
  },
});
send({event: 'monitor_ready', offset: '0x359970', signature: expected});
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=30.0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if not 1 <= args.duration <= 600:
        parser.error("--duration 必须为 1 到 600 秒")
    output = (args.output or OUTPUT_ROOT / f"eim-8.17.010-dispatcher-monitor-{datetime.now():%Y%m%d-%H%M%S}.json").resolve()
    if OUTPUT_ROOT not in output.parents:
        parser.error("输出必须位于 research-output")
    device = frida.get_local_device()
    processes = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(processes) != 1:
        raise SystemExit(f"需要恰好一个 eIM.exe，当前为 {len(processes)} 个")
    session = device.attach(int(processes[0].pid))
    script = session.create_script(SOURCE)
    records: list[dict[str, object]] = []

    def on_message(message, _data):
        if message.get("type") == "send" and isinstance(message.get("payload"), dict):
            records.append({str(key): value for key, value in message["payload"].items()})
        elif message.get("type") == "error":
            records.append({"event": "probe_error", "detail": str(message.get("stack") or message)})

    script.on("message", on_message)
    try:
        script.load()
        time.sleep(args.duration)
    finally:
        try:
            script.unload()
        finally:
            session.detach()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    calls = [record for record in records if record.get("event") == "dispatcher_call"]
    print(json.dumps({"status": "saved", "output": str(output), "calls": len(calls),
                      "commands": [record.get("command") for record in calls]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
