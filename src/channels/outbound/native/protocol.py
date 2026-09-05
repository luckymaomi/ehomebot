"""通过独立研究会话验证一条授权文本的原生分派与精确 ACK。"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history" / "eim").is_dir())
sys.path.insert(0, str(ROOT / "src"))

from channels.eim.client import active_client  # noqa: E402
from channels.eim.send import ClientLogAckVerifier, NativeMessageFactory  # noqa: E402
from core.contracts import ConversationKey  # noqa: E402
from history.eim.snapshot import discover_account_root  # noqa: E402


SCRIPT = Path(__file__).with_name("protocol.js")
RESEARCH_OUTPUT = (ROOT / "research-output").resolve()
EXPECTED_VERSION = "8.16.020"
EXPECTED_EIM_SHA256 = "950092e1407b4feb76deb7c238fded2f13d48c94c697cb9790e97ab533e9ded7"


class SendVerificationError(RuntimeError):
    pass


def _research_file(value: str) -> Path:
    path = Path(value).resolve()
    if RESEARCH_OUTPUT not in path.parents or not path.is_file():
        raise argparse.ArgumentTypeError("正文文件必须位于 research-output 且已经存在")
    return path


def _research_output(value: str) -> Path:
    path = Path(value).resolve()
    if RESEARCH_OUTPUT not in path.parents:
        raise argparse.ArgumentTypeError("证据输出必须位于 research-output")
    return path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _file_versions(path: Path) -> dict[str, str]:
    encoded = base64.b64encode(str(path).encode("utf-8")).decode("ascii")
    command = (
        f"$p=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}'));"
        "$f=Get-Item -LiteralPath $p;"
        "$v=[ordered]@{product=$f.VersionInfo.ProductVersion;file=$f.VersionInfo.FileVersion};"
        "$j=$v|ConvertTo-Json -Compress;"
        "[Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($j))"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", command],
        check=False,
        capture_output=True,
        text=True,
        encoding="ascii",
        errors="replace",
    )
    if result.returncode:
        raise SendVerificationError("无法读取 eIM 文件版本")
    try:
        return json.loads(base64.b64decode(result.stdout.strip(), validate=True).decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SendVerificationError("eIM 文件版本输出无效") from error


def _runtime_identity() -> dict[str, object]:
    device = frida.get_local_device()
    processes = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(processes) != 1:
        raise SendVerificationError(f"需要恰好一个在线 eIM.exe，当前为 {len(processes)} 个")
    runtime = active_client()
    if runtime.pid != int(processes[0].pid):
        raise SendVerificationError("登录窗口与 Frida 枚举的 eIM PID 不一致")
    versions = _file_versions(runtime.executable)
    if versions.get("product") != EXPECTED_VERSION or versions.get("file") != EXPECTED_VERSION:
        raise SendVerificationError(
            f"eIM 版本不匹配：product={versions.get('product')!r}, file={versions.get('file')!r}"
        )
    executable_hash = _sha256_file(runtime.executable)
    if executable_hash != EXPECTED_EIM_SHA256:
        raise SendVerificationError("eIM.exe SHA-256 与已验证的 8.16.020 文件不一致")
    return {
        "pid": runtime.pid,
        "executable": str(runtime.executable),
        "started_at": runtime.started_at,
        "product_version": versions["product"],
        "file_version": versions["file"],
        "sha256": executable_hash,
    }


def _write_evidence(path: Path, evidence: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise SendVerificationError(f"拒绝覆盖已有证据文件：{path}")
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--content-file", required=True, type=_research_file)
    parser.add_argument("--dispatch-timeout", type=float, default=180.0)
    parser.add_argument("--ack-timeout", type=float, default=30.0)
    parser.add_argument("--output", type=_research_output)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--health-only", action="store_true", help="只验证当前线程挂接和安全卸载，不发送消息")
    parser.add_argument("--conversation-type", required=True, choices=["personal", "group"])
    parser.add_argument("--conversation-id", required=True)
    args = parser.parse_args()
    if args.dispatch_timeout <= 0 or args.ack_timeout <= 0:
        parser.error("超时时间必须大于零")

    content = args.content_file.read_text(encoding="utf-8").rstrip("\r\n")
    if not content:
        raise SendVerificationError("正文不能为空")
    output = (
        args.output or RESEARCH_OUTPUT / f"runtime-send-{datetime.now():%Y%m%d-%H%M%S}.json"
    ).resolve()
    runtime = _runtime_identity()
    account_root = discover_account_root()
    conversation = ConversationKey(args.conversation_type, args.conversation_id)
    send_spec = NativeMessageFactory(account_root=account_root).build(conversation, content, uuid.uuid4().hex)
    content_metadata = {
        "utf8_length": len(content.encode("utf-8")),
        "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
    }
    if args.dry_run:
        print(
            json.dumps(
                {
                    "status": "dry_run_ok",
                    "pid": runtime["pid"],
                    "version": runtime["product_version"],
                    "target_count": 1,
                    "content": content_metadata,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        return 0

    specs = [] if args.health_only else [{"index": 0, **send_spec.script_payload}]
    source = SCRIPT.read_text(encoding="utf-8").replace(
        "__MESSAGE_SPECS__", json.dumps(specs, ensure_ascii=True, separators=(",", ":"))
    )
    verifier = ClientLogAckVerifier(account_root=account_root)
    cursor = verifier.arm()
    device = frida.get_local_device()
    active = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(active) != 1 or int(active[0].pid) != runtime["pid"]:
        raise SendVerificationError("发送前 eIM PID 已变化")

    records: list[dict[str, object]] = []
    script_errors: list[str] = []
    capture_paths: list[str] = []
    finished = threading.Event()
    finish_status: list[str] = []
    safe_status: list[str] = []
    lock = threading.Lock()
    capture_sequence = 0

    def on_message(message: dict[str, object], data: bytes | None) -> None:
        nonlocal capture_sequence
        if message.get("type") == "send" and isinstance(message.get("payload"), dict):
            payload = {str(key): value for key, value in message["payload"].items()}
            with lock:
                if data:
                    capture_sequence += 1
                    capture = output.with_name(f"{output.stem}-{capture_sequence:04d}.bin")
                    capture.write_bytes(data)
                    payload["capture_file"] = str(capture)
                    payload["capture_size"] = len(data)
                    payload["capture_sha256"] = hashlib.sha256(data).hexdigest()
                    capture_paths.append(str(capture))
                records.append(payload)
            if payload.get("event") == "send_complete":
                finish_status.append(str(payload.get("status")))
            elif payload.get("event") == "safe_to_unload":
                safe_status.append(str(payload.get("status")))
                finished.set()
        elif message.get("type") == "error":
            script_errors.append(str(message.get("stack") or message))
            finished.set()

    session = device.attach(int(runtime["pid"]))
    script = session.create_script(source)
    script.on("message", on_message)
    try:
        script.load()
        if not finished.wait(args.dispatch_timeout):
            raise SendVerificationError("等待当前进程自然分派调用超时，未发送任何消息")
    finally:
        try:
            script.unload()
        finally:
            session.detach()
    runtime_trace = output.with_name(f"{output.stem}-runtime.json")
    runtime_trace.write_text(
        json.dumps({"records": records, "errors": script_errors}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if script_errors:
        raise SendVerificationError("Frida 发送脚本失败：" + script_errors[0])
    if finish_status != ["ok"] or safe_status != ["ok"]:
        raise SendVerificationError(f"Frida 分派未成功完成：{finish_status!r}")

    if args.health_only:
        print(
            json.dumps(
                {
                    "status": "health_ok",
                    "pid": runtime["pid"],
                    "version": runtime["product_version"],
                    "output": str(runtime_trace),
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        return 0

    dispatched = [item for item in records if item.get("event") == "authorized_dispatch_returned"]
    preflight = [item for item in records if item.get("event") == "sendmsg_preflight"]
    if len(dispatched) != 1 or len(preflight) != 1 or not bool(preflight[0].get("valid")):
        raise SendVerificationError("授权目标的分派或 SENDMSG 预检证据无效")
    ack = verifier.verify(cursor, send_spec.message_id, args.ack_timeout)
    evidence = {
        "status": "ok",
        "sent_at": datetime.now().isoformat(timespec="seconds"),
        "runtime": runtime,
        "content": content_metadata,
        "target": {
            "kind": args.conversation_type,
            "name": send_spec.target_name,
            "message_id": send_spec.message_id,
        },
        "runtime_checks": {"dispatch_count": 1, "preflight_count": 1},
        "build_results": {send_spec.message_id: [send_spec.message_id]},
        "ack_results": {send_spec.message_id: [ack.ack_result]},
        "capture_count": len(capture_paths),
        "captures": capture_paths,
        "events": records,
        "errors": script_errors,
    }
    _write_evidence(output, evidence)
    print(
        json.dumps(
            {
                "status": "ok",
                "pid": runtime["pid"],
                "version": runtime["product_version"],
                "target_count": 1,
                "ack_result_0_count": 1,
                "message_id": send_spec.message_id,
                "output": str(output),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
