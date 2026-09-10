"""只读采集 eIM 富媒体发送的 SENDMSG 结构特征。

脚本不会调用发送接口，也不会修改客户端参数、内存或控制流。完整的
SENDMSG 结构和正文快照只写入 Git 忽略的 research-output 目录；终端只输出
类型、长度、哈希和资源字段名等用于协议归类的特征。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import frida


ROOT = next(
    parent
    for parent in Path(__file__).resolve().parents
    if (parent / "src" / "history" / "eim").is_dir()
)
SCRIPT = Path(__file__).with_name("probe_rich_media_send.js")
RESEARCH_OUTPUT = (ROOT / "research-output").resolve()

STRUCTURE_SIZE = 0x810
BODY_LENGTH_OFFSET = 0x3C
BODY_OFFSET = 0x3E
BODY_CAPACITY = 0x708
MESSAGE_TYPE_OFFSET = 0x2B

# These labels are deliberately qualified. Only text/image/audio are already
# confirmed by the current SENDMSG/history evidence; the remaining labels are
# hypotheses that the captured samples must promote or reject.
MESSAGE_TYPE_LABELS: dict[int, tuple[str, str]] = {
    0: ("text", "confirmed"),
    1: ("image", "confirmed"),
    2: ("audio", "confirmed"),
    3: ("video_candidate", "cef_wrapper_candidate"),
    4: ("video_candidate", "cloud_history_candidate"),
    5: ("file_candidate", "unconfirmed"),
    50: ("recall_candidate", "cloud_history_candidate"),
    61: ("quote_candidate", "cloud_history_candidate"),
    64: ("merged_forward_candidate", "cloud_history_candidate"),
    65: ("other_candidate", "cef_wrapper_candidate"),
}

_RESOURCE_KEY = re.compile(
    r"(?:file|image|audio|voice|video|media|resource|attach|path|url|token|uuid|id|size|name|duration|length|format)",
    re.IGNORECASE,
)
_EXTENSION = re.compile(r"\.[A-Za-z0-9]{1,8}(?:$|[?#])")
_URL = re.compile(r"(?:https?|https?)://|\\\\|/[^\s]{2,}")


def _pid(device: frida.core.Device) -> int:
    processes = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(processes) != 1:
        raise RuntimeError(f"需要恰好一个运行中的 eIM.exe，当前为 {len(processes)} 个")
    return int(processes[0].pid)


def _research_output(value: Path | None, default_name: str) -> Path:
    path = (value or RESEARCH_OUTPUT / default_name).resolve()
    if RESEARCH_OUTPUT not in path.parents:
        raise argparse.ArgumentTypeError("输出必须位于 research-output")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _login_state() -> dict[str, object]:
    command = (
        "Get-CimInstance Win32_Process | Where-Object {$_.Name -eq 'eIM.exe'} | "
        "Select-Object -First 1 ProcessId | ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return {"process_query_ok": result.returncode == 0, "eim_running": bool(result.stdout.strip())}


def _decode_body(raw: bytes) -> tuple[str | None, str]:
    if not raw:
        return "", "empty"
    utf8 = raw.decode("utf-8", errors="replace").rstrip("\x00")
    replacement_ratio = utf8.count("\ufffd") / max(len(utf8), 1)
    if replacement_ratio < 0.2:
        return utf8, "utf8"
    if len(raw) >= 2 and raw[1] == 0:
        utf16 = raw.decode("utf-16le", errors="replace").rstrip("\x00")
        return utf16, "utf16le"
    return None, "binary"


def _walk_json(value: Any, prefix: str = "") -> tuple[set[str], set[str], set[str]]:
    keys: set[str] = set()
    resource_keys: set[str] = set()
    hints: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            key_text = str(key)
            keys.add(f"{prefix}.{key_text}" if prefix else key_text)
            if _RESOURCE_KEY.search(key_text):
                resource_keys.add(key_text)
            child_prefix = f"{prefix}.{key_text}" if prefix else key_text
            child_keys, child_resource_keys, child_hints = _walk_json(child, child_prefix)
            keys.update(child_keys)
            resource_keys.update(child_resource_keys)
            hints.update(child_hints)
    elif isinstance(value, list):
        for index, child in enumerate(value[:32]):
            child_keys, child_resource_keys, child_hints = _walk_json(child, f"{prefix}[{index}]")
            keys.update(child_keys)
            resource_keys.update(child_resource_keys)
            hints.update(child_hints)
    elif isinstance(value, (str, int, float, bool)):
        text = str(value)
        if _URL.search(text):
            hints.add("url_or_path_value")
        if _EXTENSION.search(text):
            hints.add("file_extension_value")
        if re.fullmatch(r"[A-Za-z0-9+/=_-]{16,}", text):
            hints.add("token_like_value")
    return keys, resource_keys, hints


def _body_features(raw: bytes) -> dict[str, object]:
    text, encoding = _decode_body(raw)
    result: dict[str, object] = {
        "body_length": len(raw),
        "body_sha256": hashlib.sha256(raw).hexdigest(),
        "body_encoding_guess": encoding,
        "body_is_json": False,
        "json_shape": None,
        "json_keys": [],
        "resource_keys": [],
        "resource_hints": [],
    }
    if text is None:
        return result
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        result["text_shape"] = "non_json_text"
        result["resource_hints"] = sorted(
            {
                "url_or_path_value" if _URL.search(text) else "",
                "file_extension_value" if _EXTENSION.search(text) else "",
            }
            - {""}
        )
        return result
    keys, resource_keys, hints = _walk_json(value)
    result.update(
        {
            "body_is_json": True,
            "json_shape": "array" if isinstance(value, list) else "object" if isinstance(value, dict) else type(value).__name__,
            "json_keys": sorted(keys)[:256],
            "resource_keys": sorted(resource_keys),
            "resource_hints": sorted(hints),
        }
    )
    return result


def _parse_sendmsg(snapshot: bytes) -> dict[str, object]:
    if len(snapshot) != STRUCTURE_SIZE:
        raise ValueError(f"SENDMSG 快照长度不是 0x810：{len(snapshot)}")
    message_type = snapshot[MESSAGE_TYPE_OFFSET]
    body_length = int.from_bytes(snapshot[BODY_LENGTH_OFFSET : BODY_LENGTH_OFFSET + 2], "little")
    if body_length > BODY_CAPACITY:
        raise ValueError(f"SENDMSG 正文长度越界：{body_length} > {BODY_CAPACITY}")
    body = snapshot[BODY_OFFSET : BODY_OFFSET + body_length]
    label, label_source = MESSAGE_TYPE_LABELS.get(message_type, ("unknown", "unconfirmed"))
    return {
        "message_type": message_type,
        "message_type_label": label,
        "message_type_label_source": label_source,
        "message_length": body_length,
        **_body_features(body),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=180.0, help="采集窗口秒数，默认 180")
    parser.add_argument("--output", type=Path, help="输出 JSON，默认写入 research-output")
    args = parser.parse_args()
    if args.duration <= 0:
        parser.error("--duration 必须大于零")
    output = _research_output(args.output, f"rich-media-send-{datetime.now():%Y%m%d-%H%M%S}.json")

    device = frida.get_local_device()
    pid = _pid(device)
    session = device.attach(pid)
    records: list[dict[str, object]] = []
    errors: list[str] = []
    snapshots: list[str] = []
    body_files: list[str] = []
    sequence = 0

    def on_message(message: dict[str, object], data: bytes | None) -> None:
        nonlocal sequence
        if message.get("type") == "error":
            detail = str(message.get("stack") or message)
            errors.append(detail)
            print(json.dumps({"event": "frida_error", "detail": detail}, ensure_ascii=False), flush=True)
            return
        payload = message.get("payload")
        if message.get("type") != "send" or not isinstance(payload, dict):
            return
        item: dict[str, object] = {str(key): value for key, value in payload.items()}
        if data:
            sequence += 1
            snapshot_path = output.with_name(f"{output.stem}-{sequence:04d}.bin")
            snapshot_path.write_bytes(data)
            snapshots.append(str(snapshot_path))
            item["snapshot_file"] = str(snapshot_path)
            item["snapshot_sha256"] = hashlib.sha256(data).hexdigest()
            if item.get("event") == "sendmsg_call" and item.get("function") == "ParseJson" and item.get("phase") == "leave":
                try:
                    features = _parse_sendmsg(data)
                    item.update(features)
                    body_length = int(features["message_length"])
                    body_path = output.with_name(f"{output.stem}-{sequence:04d}.body")
                    body_path.write_bytes(data[BODY_OFFSET : BODY_OFFSET + body_length])
                    body_files.append(str(body_path))
                    item["body_file"] = str(body_path)
                except (TypeError, ValueError) as error:
                    item["parse_error"] = str(error)
        records.append(item)
        print(json.dumps(item, ensure_ascii=False, separators=(",", ":")), flush=True)

    script = session.create_script(SCRIPT.read_text(encoding="utf-8"))
    script.on("message", on_message)
    started = datetime.now().isoformat(timespec="seconds")
    stopped_early = False
    try:
        script.load()
        print(
            json.dumps(
                {"event": "ready", "attached_pid": pid, "duration": args.duration, "login": _login_state(), "started_at": started},
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            flush=True,
        )
        try:
            time.sleep(args.duration)
        except KeyboardInterrupt:
            stopped_early = True
            print(json.dumps({"event": "stopped_early"}, ensure_ascii=False), flush=True)
    finally:
        try:
            script.unload()
        finally:
            session.detach()

    type_counts = Counter(
        str(record["message_type"])
        for record in records
        if record.get("event") == "sendmsg_call"
        and record.get("function") == "ParseJson"
        and record.get("phase") == "leave"
        and "message_type" in record
    )
    result = {
        "status": "ok" if not errors else "error",
        "read_only": True,
        "attached_pid": pid,
        "started_at": started,
        "duration": args.duration,
        "stopped_early": stopped_early,
        "record_count": len(records),
        "parsed_sendmsg_count": sum(1 for record in records if "message_type" in record),
        "message_type_counts": dict(sorted(type_counts.items())),
        "snapshots": snapshots,
        "body_files": body_files,
        "records": records,
        "errors": errors,
    }
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {"event": "summary", "output": str(output), "parsed_sendmsg_count": result["parsed_sendmsg_count"], "message_type_counts": result["message_type_counts"]},
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
