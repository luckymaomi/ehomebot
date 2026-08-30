"""List exports from an external PE memory-image dump."""

import argparse
import json
import re
import struct
from pathlib import Path


class ExportError(RuntimeError):
    pass


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="External module memory-image dump")
    parser.add_argument(
        "--pattern",
        default="",
        help="Optional case-insensitive regular expression for export names",
    )
    return parser.parse_args()


def unpack_from(data, fmt, offset):
    size = struct.calcsize(fmt)
    if offset < 0 or offset + size > len(data):
        raise ExportError(f"PE structure exceeds image bounds at 0x{offset:x}")
    return struct.unpack_from(fmt, data, offset)


def c_string(data, offset):
    if offset < 0 or offset >= len(data):
        raise ExportError(f"PE string offset exceeds image bounds: 0x{offset:x}")
    end = data.find(b"\0", offset)
    if end < 0:
        raise ExportError(f"PE string is not terminated at 0x{offset:x}")
    return data[offset:end].decode("ascii", errors="replace")


def exports(data):
    if data[:2] != b"MZ":
        raise ExportError("Image does not begin with an MZ header")
    pe_offset = unpack_from(data, "<I", 0x3C)[0]
    if data[pe_offset : pe_offset + 4] != b"PE\0\0":
        raise ExportError("Image has no PE signature")
    optional_offset = pe_offset + 24
    optional_magic = unpack_from(data, "<H", optional_offset)[0]
    if optional_magic == 0x10B:
        data_directory_offset = optional_offset + 96
    elif optional_magic == 0x20B:
        data_directory_offset = optional_offset + 112
    else:
        raise ExportError(f"Unsupported PE optional-header magic: 0x{optional_magic:x}")

    export_rva, export_size = unpack_from(data, "<II", data_directory_offset)
    if not export_rva or not export_size:
        return []
    fields = unpack_from(data, "<IIHHIIIIIII", export_rva)
    ordinal_base = fields[5]
    function_count = fields[6]
    name_count = fields[7]
    function_table = fields[8]
    name_table = fields[9]
    ordinal_table = fields[10]
    result = []
    for index in range(name_count):
        name_rva = unpack_from(data, "<I", name_table + index * 4)[0]
        function_index = unpack_from(data, "<H", ordinal_table + index * 2)[0]
        if function_index >= function_count:
            raise ExportError(f"Export ordinal index is out of range: {function_index}")
        function_rva = unpack_from(data, "<I", function_table + function_index * 4)[0]
        forwarded_to = None
        return_constant = None
        if export_rva <= function_rva < export_rva + export_size:
            forwarded_to = c_string(data, function_rva)
        elif (
            function_rva + 6 <= len(data)
            and data[function_rva] == 0xB8
            and data[function_rva + 5] == 0xC3
        ):
            return_constant = unpack_from(data, "<I", function_rva + 1)[0]
        result.append(
            {
                "ordinal": ordinal_base + function_index,
                "name": c_string(data, name_rva),
                "rva": f"0x{function_rva:08x}",
                "forwarded_to": forwarded_to,
                "return_constant": return_constant,
            }
        )
    return result


def main():
    args = parse_args()
    image = args.image.resolve()
    if not image.is_file():
        raise SystemExit(f"Image not found: {image}")
    try:
        matcher = re.compile(args.pattern, re.IGNORECASE) if args.pattern else None
        items = exports(image.read_bytes())
    except (ExportError, OSError, re.error) as error:
        raise SystemExit(str(error)) from error
    selected = [item for item in items if not matcher or matcher.search(item["name"])]
    summary = {
        "image": str(image),
        "exports": len(items),
        "matched": len(selected),
        "items": selected,
    }
    print("EIM_PE_EXPORTS " + json.dumps(summary, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
