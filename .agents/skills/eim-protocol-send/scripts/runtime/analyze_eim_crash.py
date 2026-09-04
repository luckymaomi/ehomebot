"""只读解析 eIM Windows minidump，输出异常线程、模块和栈候选。"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

import capstone
import pefile
from minidump.minidumpfile import MinidumpFile


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history" / "eim").is_dir())
RESEARCH_OUTPUT = (ROOT / "research-output").resolve()


def _dump_path(value: str) -> Path:
    return Path(value).resolve()


def _research_path(value: str) -> Path:
    path = Path(value).resolve()
    if RESEARCH_OUTPUT not in path.parents:
        raise argparse.ArgumentTypeError("输入和输出必须位于 research-output")
    return path


def _module_for(modules, address: int):
    for module in modules:
        base = int(module.baseaddress)
        end = base + int(module.size)
        if base <= address < end:
            return {
                "name": str(module.name),
                "base": f"0x{base:08x}",
                "offset": f"0x{address - base:x}",
            }
    return None


def _read_stack(reader, address: int, size: int) -> bytes:
    try:
        return bytes(reader.read(address, size))
    except Exception:
        return b""


def _disassemble(reader, address: int, module) -> list[dict[str, object]]:
    raw = _read_stack(reader, address, 64)
    if not raw:
        return []
    result = []
    for instruction in capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32).disasm(raw, address):
        result.append({
            "address": f"0x{instruction.address:08x}",
            "module": _module_for(module, instruction.address),
            "mnemonic": instruction.mnemonic,
            "op_str": instruction.op_str,
            "size": instruction.size,
        })
        if len(result) >= 12:
            break
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dump", type=_dump_path)
    parser.add_argument("--output", type=_research_path)
    parser.add_argument("--stack-words", type=int, default=32)
    args = parser.parse_args()
    if not args.dump.is_file():
        parser.error(f"dump 不存在：{args.dump}")
    if args.stack_words <= 0 or args.stack_words > 256:
        parser.error("--stack-words 必须在 1 到 256 之间")

    dump = MinidumpFile.parse(str(args.dump))
    reader = dump.get_reader()
    modules = list(dump.modules.modules)
    exceptions = []
    for record in dump.exception.exception_records:
        thread = next((item for item in dump.threads.threads if item.ThreadId == record.ThreadId), None)
        if thread is None or thread.ContextObject is None:
            continue
        context = thread.ContextObject
        registers = {
            name: int(getattr(context, name))
            for name in ("Eip", "Esp", "Ebp", "Eax", "Ebx", "Ecx", "Edx", "Esi", "Edi", "EFlags")
        }
        stack = _read_stack(reader, registers["Esp"], args.stack_words * 4)
        stack_addresses = [int.from_bytes(stack[index : index + 4], "little") for index in range(0, len(stack) - 3, 4)]
        exceptions.append({
            "thread_id": f"0x{record.ThreadId:08x}",
            "exception_code": str(record.ExceptionRecord.ExceptionCode),
            "exception_address": f"0x{int(record.ExceptionRecord.ExceptionAddress):08x}",
            "exception_information": [int(value) for value in record.ExceptionRecord.ExceptionInformation],
            "registers": {name: f"0x{value:08x}" for name, value in registers.items()},
            "exception_module": _module_for(modules, registers["Eip"]),
            "stack_candidates": [
                {"address": f"0x{address:08x}", "module": _module_for(modules, address)}
                for address in stack_addresses
                if _module_for(modules, address)
            ],
            "exception_disassembly": _disassemble(reader, registers["Eip"], modules),
            "thread_present": thread is not None,
        })

    executable = next((module for module in modules if str(module.name).lower().endswith("eim.exe")), None)
    pe_metadata = None
    if executable:
        try:
            pe = pefile.PE(str(executable.name), fast_load=True)
            pe_metadata = {
                "timestamp": int(pe.FILE_HEADER.TimeDateStamp),
                "image_base": f"0x{int(pe.OPTIONAL_HEADER.ImageBase):08x}",
                "entry_point": f"0x{int(pe.OPTIONAL_HEADER.AddressOfEntryPoint):x}",
            }
            pe.close()
        except (OSError, pefile.PEFormatError):
            pe_metadata = None

    result = {
        "status": "ok",
        "read_only": True,
        "dump": str(args.dump),
        "parsed_at": datetime.now().isoformat(timespec="seconds"),
        "module_count": len(modules),
        "eim_pe": pe_metadata,
        "exceptions": exceptions,
    }
    output = (args.output or RESEARCH_OUTPUT / f"eim-crash-{datetime.now():%Y%m%d-%H%M%S}.json").resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "ok", "output": str(output), "exception_count": len(exceptions)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
