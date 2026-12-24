"""只读扫描当前 eIM 进程中的 command=61 dispatcher/thunk 指令特征。"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "channels").is_dir())
OUTPUT_ROOT = (ROOT / "research-output").resolve()

SOURCE = r"""
'use strict';
const eim = Process.getModuleByName('eIM.exe');
function offset(address) { return address.sub(eim.base).toString(); }
function bytes(address, count) {
  const raw = new Uint8Array(address.readByteArray(count));
  return Array.from(raw, value => value.toString(16).padStart(2, '0')).join(' ');
}
function scan(pattern, label) {
  let hits = [];
  try {
    hits = Memory.scanSync(eim.base, eim.size, pattern).map(item => ({
      address: item.address.toString(), offset: offset(item.address), bytes: bytes(item.address, 16),
    }));
  } catch (error) {
    send({event: 'scan_error', label, detail: String(error)});
  }
  send({event: 'scan', label, pattern, module: {base: eim.base.toString(), size: eim.size}, hits});
}
send({event: 'module', name: eim.name, base: eim.base.toString(), size: eim.size});
scan('55 8d ac 24', 'dispatcher_prologue');
scan('8b 44 24 10', 'dispatch_thunk_prologue');
function disassemble(rva, count) {
  let cursor = eim.base.add(rva);
  const instructions = [];
  try {
    for (let index = 0; index < count; index++) {
      const instruction = Instruction.parse(cursor);
      instructions.push({address: instruction.address.toString(), offset: offset(cursor),
        mnemonic: instruction.mnemonic, operands: instruction.opStr});
      cursor = instruction.next;
    }
  } catch (error) {
    instructions.push({error: String(error)});
  }
  send({event: 'disassembly', offset: `0x${rva.toString(16)}`, instructions});
}
[0x30f720, 0x332500, 0x335660, 0x33c8e0, 0x33cd50, 0x33d470, 0x33dad0, 0x33e7f0, 0x33f460].forEach(rva => disassemble(rva, 48));
const candidates = Memory.scanSync(eim.base, eim.size, '55 8d ac 24').map(item => item.address);
const dispatcherCandidates = [];
for (const entry of candidates) {
  let cursor = entry;
  let frameSize = null;
  let foundFirst = false;
  let foundSecond = false;
  let endedWithRet8 = false;
  const instructions = [];
  try {
    for (let index = 0; index < 500; index++) {
      const instruction = Instruction.parse(cursor);
      const text = `${instruction.mnemonic} ${instruction.opStr}`;
      instructions.push({offset: offset(cursor), text});
      if (index === 1) {
        const match = instruction.opStr.match(/\[esp\s*-\s*(0x[0-9a-f]+|\d+)\]/i);
        if (match) frameSize = Number(match[1]);
      }
      if (frameSize !== null) {
        const argOne = frameSize + 8;
        const argTwo = frameSize + 12;
        if (instruction.opStr.includes(`[ebp + ${argOne.toString(16)}`) || instruction.opStr.includes(`[ebp + 0x${argOne.toString(16)}`)) foundFirst = true;
        if (instruction.opStr.includes(`[ebp + ${argTwo.toString(16)}`) || instruction.opStr.includes(`[ebp + 0x${argTwo.toString(16)}`)) foundSecond = true;
      }
      cursor = instruction.next;
      if (instruction.mnemonic === 'ret') {
        endedWithRet8 = instruction.opStr.trim() === '8';
        break;
      }
    }
  } catch (_) {}
  if (endedWithRet8 && foundFirst && foundSecond) {
    dispatcherCandidates.push({offset: offset(entry), frame_size: frameSize,
      first_arg_seen: foundFirst, second_arg_seen: foundSecond,
      instructions: instructions.filter(item => /call|jmp|cmp|ret/.test(item.text)).slice(0, 80)});
  }
}
send({event: 'dispatcher_candidates', count: dispatcherCandidates.length, candidates: dispatcherCandidates});
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=3.0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.duration <= 0:
        parser.error("--duration 必须大于零")
    output = (args.output or OUTPUT_ROOT / "eim-8.17.010-dispatcher-scan.json").resolve()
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
    print(json.dumps({"status": "saved", "output": str(output), "record_count": len(records)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
