"""用独立 8.17.010 取证适配器验证一条文本 SENDMSG 与唯一 ACK。"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "channels").is_dir())
SKILL_ROOT = ROOT / ".agents" / "skills" / "eim-protocol-send"
SCRIPT = SKILL_ROOT / "scripts" / "runtime" / "probe_8_17_010_command61.js"
RESEARCH_OUTPUT = (ROOT / "research-output").resolve()
sys.path.insert(0, str(ROOT / "src"))

from channels.eim.client import active_client  # noqa: E402
from channels.eim.send import ClientLogAckVerifier, NativeMessageFactory  # noqa: E402
from core.contracts import ConversationKey  # noqa: E402
from history.eim.snapshot import discover_account_root  # noqa: E402


def _research_file(value: str) -> Path:
    path = Path(value).resolve()
    if RESEARCH_OUTPUT not in path.parents or not path.is_file():
        raise argparse.ArgumentTypeError("版本证据必须位于 research-output 且已经存在")
    return path


def _research_output(value: str) -> Path:
    path = Path(value).resolve()
    if RESEARCH_OUTPUT not in path.parents:
        raise argparse.ArgumentTypeError("输出必须位于 research-output")
    return path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", required=True, type=_research_file)
    parser.add_argument("--conversation-type", required=True, choices=["personal", "group"])
    parser.add_argument("--conversation-id", required=True)
    parser.add_argument("--output", required=True, type=_research_output)
    parser.add_argument("--dispatch-timeout", type=float, default=180.0)
    parser.add_argument("--ack-timeout", type=float, default=30.0)
    args = parser.parse_args(argv)
    if args.dispatch_timeout <= 0 or args.ack_timeout <= 0:
        parser.error("超时时间必须大于零")
    if args.output.exists():
        parser.error(f"拒绝覆盖已有证据文件：{args.output}")

    try:
        evidence = json.loads(args.evidence.read_text(encoding="utf-8"))
        expected_version = str(evidence["file_version"])
        expected_hash = str(evidence["sha256"]).lower()
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise SystemExit("8.17.010 客户端身份样本无效") from exc
    if expected_version != "8.17.010" or len(expected_hash) != 64:
        raise SystemExit("身份样本不是完整的 8.17.010 证据")

    runtime = active_client()
    current_hash = _sha256(runtime.executable)
    if runtime.version != expected_version or current_hash != expected_hash:
        raise SystemExit("当前 eIM 版本或文件指纹与已采集 8.17.010 样本不一致")
    device = frida.get_local_device()
    processes = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(processes) != 1 or int(processes[0].pid) != runtime.pid:
        raise SystemExit("当前 eIM 进程与已确认客户端不一致")

    account_root = discover_account_root()
    conversation = ConversationKey(args.conversation_type, args.conversation_id)
    content = f"EhomeBot 8.17.010 兼容性验证（{args.conversation_type}）"
    spec = NativeMessageFactory(account_root=account_root).build(conversation, content, uuid.uuid4().hex)
    source = SCRIPT.read_text(encoding="utf-8").replace(
        "__MESSAGE_SPEC__", json.dumps(spec.script_payload, ensure_ascii=True, separators=(",", ":"))
    )
    verifier = ClientLogAckVerifier(account_root=account_root)
    cursor = verifier.arm()

    records: list[dict[str, object]] = []
    errors: list[str] = []
    capture_paths: list[str] = []
    finished = threading.Event()
    dispatched = threading.Event()
    capture_sequence = 0

    def on_message(message: dict[str, object], data: bytes | None) -> None:
        nonlocal capture_sequence
        if message.get("type") == "error":
            errors.append(str(message.get("stack") or message))
            finished.set()
            return
        payload = message.get("payload")
        if message.get("type") != "send" or not isinstance(payload, dict):
            return
        item = {str(key): value for key, value in payload.items()}
        if data:
            capture_sequence += 1
            capture = args.output.with_name(f"{args.output.stem}-{capture_sequence:04d}.bin")
            capture.write_bytes(data)
            item["capture_file"] = str(capture)
            item["capture_size"] = len(data)
            item["capture_sha256"] = hashlib.sha256(data).hexdigest()
            capture_paths.append(str(capture))
        records.append(item)
        if item.get("event") == "authorized_dispatch_returned":
            dispatched.set()
        if item.get("event") in {"safe_to_unload", "send_failure"}:
            finished.set()

    session = device.attach(runtime.pid)
    script = session.create_script(source)
    script.on("message", on_message)
    failure = ""
    try:
        script.load()
        if not finished.wait(args.dispatch_timeout):
            failure = "等待自然客户端分派超时，未确认发送"
    except Exception as exc:
        failure = str(exc)
    finally:
        try:
            script.unload()
        except Exception as exc:
            errors.append(f"unload: {exc}")
        try:
            session.detach()
        except Exception as exc:
            errors.append(f"detach: {exc}")

    runtime_trace = args.output.with_name(f"{args.output.stem}-runtime.json")
    runtime_trace.write_text(json.dumps({"records": records, "errors": errors}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if failure:
        raise RuntimeError(f"8.17.010 取证发送失败：{failure}；证据：{runtime_trace}")
    if errors:
        raise RuntimeError(f"8.17.010 Frida 脚本异常：{errors[0]}；证据：{runtime_trace}")
    if not dispatched.is_set():
        raise RuntimeError(f"8.17.010 没有确认 command=61 分派；证据：{runtime_trace}")
    ack = verifier.verify(cursor, spec.message_id, args.ack_timeout)
    result = {
        "status": "ok",
        "sent_at": datetime.now().isoformat(timespec="seconds"),
        "runtime": {"pid": runtime.pid, "version": runtime.version, "sha256": current_hash},
        "target": {"kind": args.conversation_type, "id": args.conversation_id,
                   "name": spec.target_name, "message_id": spec.message_id},
        "content": {"utf8_length": len(content.encode("utf-8")), "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest()},
        "dispatcher_offset": "0x359970",
        "dispatch_count": 1,
        "builder_count": ack.builder_count,
        "ack_count": ack.ack_count,
        "ack_result": ack.ack_result,
        "captures": capture_paths,
        "runtime_trace": str(runtime_trace),
    }
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "target": spec.target_name,
                      "message_id": spec.message_id, "ack_result": ack.ack_result,
                      "output": str(args.output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
