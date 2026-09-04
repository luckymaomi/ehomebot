"""用已采集的进程期 AES 密钥验证 SENDMSG 明文与网络帧。"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
from datetime import datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history" / "eim").is_dir())
RESEARCH = (ROOT / "research-output").resolve()


def _research_file(value: str) -> Path:
    path = Path(value).resolve()
    if RESEARCH not in path.parents or not path.is_file():
        raise argparse.ArgumentTypeError("输入必须是 research-output 中的文件")
    return path


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _compact_sendmsg(snapshot: bytes) -> tuple[bytes, dict[str, int]]:
    if len(snapshot) != 0x810:
        raise ValueError(f"SENDMSG 快照长度不是 0x810：{len(snapshot)}")
    message_length = struct.unpack_from(">H", snapshot, 0x3C)[0]
    main_length = 0x3E + message_length
    at_count = snapshot[0x747]
    at_tail_length = 2 + at_count * 4
    if main_length > 0x746 or 0x746 + at_tail_length > len(snapshot):
        raise ValueError("SENDMSG 紧凑长度越界")
    compact = snapshot[:main_length] + snapshot[0x746 : 0x746 + at_tail_length]
    return compact, {
        "message_length": message_length,
        "main_length": main_length,
        "at_count": at_count,
        "at_tail_length": at_tail_length,
        "compact_length": len(compact),
    }


def _decrypt_frame(frame: bytes, key: bytes) -> tuple[bytes, dict[str, Any]]:
    if len(frame) < 6 or frame[0] != 0x67:
        raise ValueError("网络帧不是 0x67 IM 加密封装")
    declared_length = struct.unpack_from(">I", frame, 1)[0]
    remainder = frame[5]
    ciphertext = frame[6:]
    if declared_length != len(frame):
        raise ValueError(f"网络帧声明长度 {declared_length} 与实际长度 {len(frame)} 不同")
    if remainder > 15 or not ciphertext or len(ciphertext) % 16:
        raise ValueError("IM AES 密文长度或余数字段无效")
    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    plaintext_length = len(padded) if remainder == 0 else len(padded) - 16 + remainder
    if plaintext_length < 0 or any(padded[plaintext_length:]):
        raise ValueError("IM AES 零填充验证失败")
    return padded[:plaintext_length], {
        "outer_type": "0x67",
        "network_length": len(frame),
        "declared_length": declared_length,
        "remainder": remainder,
        "ciphertext_length": len(ciphertext),
        "cipher_block_count": len(ciphertext) // 16,
        "plaintext_length": plaintext_length,
        "zero_padding_length": len(padded) - plaintext_length,
    }


def _records(capture: dict[str, Any], event: str) -> list[dict[str, Any]]:
    records = capture.get("records")
    if not isinstance(records, list):
        raise ValueError("dispatch 采集缺少 records")
    return [record for record in records if isinstance(record, dict) and record.get("event") == event]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", required=True, type=_research_file, help="sendmsg-dispatch JSON")
    parser.add_argument("--key", required=True, type=_research_file, help="16 字节进程期 AES 密钥")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    key = args.key.read_bytes()
    if len(key) != 16:
        parser.error("--key 必须是 16 字节 AES-128 密钥")
    capture = json.loads(args.capture.read_text(encoding="utf-8"))
    hton_records = [
        record
        for record in _records(capture, "sendmsg_call")
        if record.get("function") == "hton" and record.get("phase") == "leave"
    ]
    network_records = _records(capture, "network_send")
    pairs: list[dict[str, Any]] = []
    used_snapshots: set[str] = set()
    for network in network_records:
        capture_file = network.get("capture_file")
        if not isinstance(capture_file, str):
            continue
        frame_path = _research_file(capture_file)
        frame = frame_path.read_bytes()
        if len(frame) < 6 or frame[0] != 0x67 or (len(frame) - 6) % 16:
            continue
        plaintext, frame_facts = _decrypt_frame(frame, key)
        matches: list[tuple[dict[str, Any], bytes, dict[str, int]]] = []
        for record in hton_records:
            snapshot_file = record.get("capture_file")
            if not isinstance(snapshot_file, str) or snapshot_file in used_snapshots:
                continue
            snapshot = _research_file(snapshot_file).read_bytes()
            compact, compact_facts = _compact_sendmsg(snapshot)
            if plaintext.endswith(compact):
                matches.append((record, compact, compact_facts))
        if not matches:
            continue
        if len(matches) != 1:
            raise ValueError(f"网络帧 {frame_path.name} 对应多个 SENDMSG 快照：{len(matches)}")
        record, compact, compact_facts = matches[0]
        snapshot_file = str(record["capture_file"])
        used_snapshots.add(snapshot_file)
        internal_header = plaintext[: -len(compact)]
        if len(internal_header) != 8:
            raise ValueError(f"SENDMSG 内部头长度不是 8：{len(internal_header)}")
        total_length, command, sequence = struct.unpack(">HHI", internal_header)
        if total_length != len(plaintext):
            raise ValueError(
                f"SENDMSG 内部头声明长度 {total_length} 与明文长度 {len(plaintext)} 不同"
            )
        pairs.append(
            {
                "network_capture": frame_path.name,
                "sendmsg_capture": Path(snapshot_file).name,
                **frame_facts,
                **compact_facts,
                "internal_header_length": len(internal_header),
                "internal_declared_length": total_length,
                "command": f"0x{command:04x}",
                "sequence": sequence,
                "internal_header_sha256": _sha256(internal_header),
                "compact_sha256": _sha256(compact),
                "plaintext_sha256": _sha256(plaintext),
                "compact_matches_plaintext_tail": True,
                "aes": "AES-128-ECB",
                "padding": "zero-with-remainder-prefix",
            }
        )
    if not pairs:
        raise ValueError("未找到可验证的 0x67 SENDMSG 网络帧")
    if len(used_snapshots) != len(hton_records):
        raise ValueError(
            f"hton 快照未全部匹配：已匹配 {len(used_snapshots)}，总数 {len(hton_records)}"
        )

    output = (
        args.output
        or ROOT / "research-output" / f"sendmsg-frame-analysis-{datetime.now():%Y%m%d-%H%M%S}.json"
    ).resolve()
    if RESEARCH not in output.parents:
        parser.error("输出必须位于 research-output")
    result = {
        "status": "ok",
        "capture": str(args.capture),
        "key_capture": str(args.key),
        "analyzed_at": datetime.now().isoformat(timespec="seconds"),
        "pair_count": len(pairs),
        "pairs": pairs,
    }
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"output": str(output), "pair_count": len(pairs)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
