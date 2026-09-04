"""通过当前 eIM 分派器向已授权目标发送文本，并验证精确 ACK。"""

from __future__ import annotations

import argparse
import base64
import collections
import hashlib
import json
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history" / "eim").is_dir())
HISTORY_SCRIPTS = ROOT / ".agents" / "skills" / "eim-history-export" / "scripts"
DATABASE_SCRIPTS = HISTORY_SCRIPTS / "database"
HISTORY_RUNTIME_SCRIPTS = HISTORY_SCRIPTS / "runtime"
sys.path.insert(0, str(DATABASE_SCRIPTS))
sys.path.insert(0, str(HISTORY_RUNTIME_SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from eim_runtime import logged_in_eim  # noqa: E402
from eim_sqlite_snapshot import connect_snapshot, discover_account_root  # noqa: E402


SCRIPT = Path(__file__).with_name("send_authorized_message.js")
RESEARCH_OUTPUT = (ROOT / "research-output").resolve()
EXPECTED_VERSION = "8.16.020"
EXPECTED_EIM_SHA256 = "950092e1407b4feb76deb7c238fded2f13d48c94c697cb9790e97ab533e9ded7"
AUTHORIZED_TARGETS = (
    ("personal", "陈明旺"),
    ("personal", "刘玉琨"),
    ("group", "杂多"),
)
ACK_PATTERN = re.compile(r"SendMsgAck.*?msgID:\s*(\d+)\s*,\s*result:\s*(-?\d+)")
BUILD_PATTERN = re.compile(r"buildSendMsgReq.*?msgID:\s*(\d+)")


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
    runtime = logged_in_eim()
    pid = int(runtime["pid"])
    if pid != int(processes[0].pid):
        raise SendVerificationError("登录窗口与 Frida 枚举的 eIM PID 不一致")
    executable = Path(runtime["executable"]).resolve()
    versions = _file_versions(executable)
    if versions.get("product") != EXPECTED_VERSION or versions.get("file") != EXPECTED_VERSION:
        raise SendVerificationError(
            f"eIM 版本不匹配：product={versions.get('product')!r}, file={versions.get('file')!r}"
        )
    executable_hash = _sha256_file(executable)
    if executable_hash != EXPECTED_EIM_SHA256:
        raise SendVerificationError("eIM.exe SHA-256 与已验证的 8.16.020 文件不一致")
    return {
        "pid": pid,
        "executable": str(executable),
        "started_at": runtime["started_at"],
        "product_version": versions["product"],
        "file_version": versions["file"],
        "sha256": executable_hash,
    }


def _unique(rows: list[object], description: str):
    if len(rows) != 1:
        raise SendVerificationError(f"{description} 必须唯一匹配，当前为 {len(rows)} 条")
    return rows[0]


def _message_id_state(message_db, current_user_id: int) -> dict[str, object]:
    rows = message_db.execute(
        "SELECT CAST(msgid_ AS INTEGER) AS msgid, msgTime, senderRoleType, senderRoleID "
        "FROM t_msg_records WHERE senderID = ? AND msgTime > 0 AND CAST(msgid_ AS INTEGER) > 0 "
        "ORDER BY msgTime DESC, CAST(msgid_ AS INTEGER) DESC",
        (current_user_id,),
    ).fetchall()
    if not rows:
        raise SendVerificationError("当前发送者没有可用于恢复消息 ID 的历史记录")

    epochs = collections.Counter((int(row["msgid"]) >> 8) - int(row["msgTime"]) for row in rows)
    ranked = epochs.most_common(2)
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        raise SendVerificationError("消息 ID 主纪元出现并列，拒绝生成")
    epoch, evidence_count = ranked[0]
    family = [row for row in rows if abs(((int(row["msgid"]) >> 8) - int(row["msgTime"])) - epoch) <= 2]
    if evidence_count < 3 or not family:
        raise SendVerificationError("消息 ID 主纪元证据不足")
    latest = max(family, key=lambda row: (int(row["msgTime"]), int(row["msgid"])))
    recent_roles = collections.Counter(
        (int(row["senderRoleType"]), int(row["senderRoleID"]))
        for row in family[:50]
        if row["senderRoleType"] is not None and row["senderRoleID"] is not None
    ).most_common(2)
    if not recent_roles or (len(recent_roles) > 1 and recent_roles[0][1] == recent_roles[1][1]):
        raise SendVerificationError("当前发送者最近角色字段没有唯一众数")
    (sender_role_type, sender_role_id), role_evidence_count = recent_roles[0]
    if sender_role_id != current_user_id or role_evidence_count < 3:
        raise SendVerificationError("当前发送者最近角色字段与登录账号不一致或证据不足")
    return {
        "epoch": int(epoch),
        "evidence_count": int(evidence_count),
        "latest_id": int(latest["msgid"]),
        "latest_time": int(latest["msgTime"]),
        "latest_sequence": int(latest["msgid"]) & 0xFF,
        "sender_role_id": sender_role_id,
        "sender_role_type": sender_role_type,
        "role_evidence_count": role_evidence_count,
        "existing_ids": {int(row["msgid"]) for row in rows},
    }


def _database_context(content: str) -> tuple[list[dict[str, object]], dict[str, object]]:
    account_root = discover_account_root()
    message_db = connect_snapshot(account_root / "db" / "msg.db")
    contact_db = connect_snapshot(account_root / "db" / "contact.db")
    user_db = connect_snapshot(account_root.parent / "userdb" / "user.db")
    try:
        login_rows = user_db.execute(
            "SELECT eid_, ucode, name, timestamp FROM t_login_user "
            "WHERE timestamp = (SELECT MAX(timestamp) FROM t_login_user)"
        ).fetchall()
        login = _unique(login_rows, "当前登录账号")
        if str(login["ucode"]) != account_root.name:
            raise SendVerificationError("最新账号数据库与当前登录账号目录不一致")
        current_user_id = int(login["eid_"])

        targets: list[dict[str, object]] = []
        for target_kind, target_name in AUTHORIZED_TARGETS:
            if target_kind == "personal":
                employee = _unique(
                    contact_db.execute(
                        "SELECT eid_, ucode, name FROM t_emps WHERE name = ?", (target_name,)
                    ).fetchall(),
                    f"授权联系人 {target_name}",
                )
                session = _unique(
                    contact_db.execute(
                        "SELECT sid_, uid_, type, title FROM t_session "
                        "WHERE type = 0 AND CAST(sid_ AS TEXT) = CAST(? AS TEXT) AND uid_ = ?",
                        (employee["eid_"], current_user_id),
                    ).fetchall(),
                    f"当前账号的授权私聊 {target_name}",
                )
                targets.append(
                    {
                        "kind": target_kind,
                        "name": target_name,
                        "recipient_id": int(employee["eid_"]),
                        "session_id": str(session["sid_"]),
                    }
                )
            else:
                session = _unique(
                    contact_db.execute(
                        "SELECT sid_, uid_, type, title FROM t_session "
                        "WHERE type = 1 AND title = ? AND uid_ = ?",
                        (target_name, current_user_id),
                    ).fetchall(),
                    f"当前账号的授权群聊 {target_name}",
                )
                targets.append(
                    {
                        "kind": target_kind,
                        "name": target_name,
                        "recipient_id": None,
                        "session_id": str(session["sid_"]),
                    }
                )

        state = _message_id_state(message_db, current_user_id)
        now = int(time.time())
        if now < int(state["latest_time"]):
            raise SendVerificationError("系统时间早于消息 ID 主族的最近记录")
        payload_bytes = bytes(10) + content.encode("utf-8")
        if len(payload_bytes) > 0x707:
            raise SendVerificationError("正文超过 SENDMSG 文本容量")

        messages: list[dict[str, object]] = []
        sequence_base = int(state["latest_sequence"]) + 1
        previous_id = int(state["latest_id"])
        existing_ids = state.pop("existing_ids")
        for index, target in enumerate(targets):
            sequence_value = sequence_base + index
            send_time = now + sequence_value // 256
            sequence = sequence_value & 0xFF
            message_id = ((int(state["epoch"]) + send_time) << 8) | sequence
            if message_id in existing_ids or message_id <= previous_id:
                raise SendVerificationError("生成的消息 ID 碰撞或不满足单调性")
            previous_id = message_id
            message = {
                "senderID": current_user_id,
                "senderRoleType": state["sender_role_type"],
                "senderRoleID": state["sender_role_id"],
                "recverRoleType": 0,
                "msgID": str(message_id),
                "sessionType": 0 if target["kind"] == "personal" else 1,
                "msgType": 0,
                "readEcho": 1,
                "allReply": 0,
                "srcMsgID": "0",
                "sendTime": send_time,
                "msgTotal": 0,
                "msgSeq": 0,
                "msgLen": len(payload_bytes),
                "aszMessage": payload_bytes.hex(),
                "isAtMsg": False,
                "atUserArry": [],
            }
            if target["kind"] == "personal":
                message["recverID"] = target["recipient_id"]
            else:
                message["sessionID"] = target["session_id"]
            messages.append(
                {
                    "index": index,
                    "target_kind": target["kind"],
                    "target_name": target["name"],
                    "message_id": str(message_id),
                    "send_time": send_time,
                    "json": message,
                    "route_hash": hashlib.sha256(
                        f"{target['kind']}:{target['session_id']}:{target['recipient_id']}".encode("utf-8")
                    ).hexdigest(),
                }
            )
        state["account_hash"] = hashlib.sha256(account_root.name.encode("utf-8")).hexdigest()
        state["current_user_hash"] = hashlib.sha256(str(current_user_id).encode("ascii")).hexdigest()
        state.pop("latest_id", None)
        state.pop("epoch", None)
        state.pop("sender_role_id", None)
        return messages, state
    finally:
        message_db.close()
        contact_db.close()
        user_db.close()


def _log_path() -> Path:
    account_root = discover_account_root()
    path = account_root.parent / "log" / f"{datetime.now():%Y%m%d}.log"
    if not path.is_file():
        raise SendVerificationError(f"当前 eIM 日志不存在：{path}")
    return path


def _wait_for_acks(log_path: Path, offset: int, expected_ids: set[str], timeout: float) -> dict[str, list[int]]:
    deadline = time.monotonic() + timeout
    results = {message_id: [] for message_id in expected_ids}
    while time.monotonic() < deadline:
        with log_path.open("rb") as stream:
            stream.seek(offset)
            text = stream.read().decode("gb18030", errors="replace")
        current = {message_id: [] for message_id in expected_ids}
        for match in ACK_PATTERN.finditer(text):
            message_id, result = match.groups()
            if message_id in current:
                current[message_id].append(int(result))
        results = current
        if all(values for values in results.values()):
            return results
        time.sleep(0.2)
    return results


def _wait_for_builds(log_path: Path, offset: int, expected_ids: set[str], timeout: float) -> dict[str, list[str]]:
    deadline = time.monotonic() + timeout
    results = {message_id: [] for message_id in expected_ids}
    while time.monotonic() < deadline:
        with log_path.open("rb") as stream:
            stream.seek(offset)
            text = stream.read().decode("gb18030", errors="replace")
        current = {message_id: [] for message_id in expected_ids}
        for match in BUILD_PATTERN.finditer(text):
            message_id = match.group(1)
            if message_id in current:
                current[message_id].append(message_id)
        results = current
        if all(values == [message_id] for message_id, values in results.items()):
            return results
        time.sleep(0.2)
    return results


def _validate_runtime(records: list[dict[str, object]], messages: list[dict[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for message in messages:
        index = message["index"]
        message_id = message["message_id"]
        dispatched = [
            item for item in records
            if item.get("event") == "authorized_dispatch_returned" and item.get("message_index") == index
        ]
        preflight = [
            item for item in records
            if item.get("event") == "sendmsg_preflight" and item.get("message_index") == index
        ]
        if len(dispatched) != 1 or len(preflight) != 1 or not bool(preflight[0].get("valid")):
            raise SendVerificationError(f"{message['target_kind']}:{message['target_name']} 的分派或 SENDMSG 预检证据无效")
        result[str(index)] = {
            "dispatch_count": 1,
            "preflight_count": 1,
        }
    return result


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
    parser.add_argument("--target", choices=["陈明旺", "刘玉琨", "杂多"], help="只处理一个已授权目标")
    args = parser.parse_args()
    if args.dispatch_timeout <= 0 or args.ack_timeout <= 0:
        parser.error("超时时间必须大于零")

    content = args.content_file.read_text(encoding="utf-8").rstrip("\r\n")
    if not content:
        raise SendVerificationError("正文不能为空")
    output = (
        args.output
        or RESEARCH_OUTPUT / f"authorized-send-{datetime.now():%Y%m%d-%H%M%S}.json"
    ).resolve()
    runtime = _runtime_identity()
    messages, id_state = _database_context(content)
    if args.target:
        messages = [item for item in messages if item["target_name"] == args.target]
        if len(messages) != 1:
            raise SendVerificationError(f"授权目标 {args.target} 未能唯一匹配")
    content_metadata = {
        "utf8_length": len(content.encode("utf-8")),
        "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
    }
    safe_targets = [
        {
            "index": item["index"],
            "kind": item["target_kind"],
            "name": item["target_name"],
            "message_id": item["message_id"],
            "send_time": item["send_time"],
            "route_hash": item["route_hash"],
        }
        for item in messages
    ]
    if args.dry_run:
        print(
            json.dumps(
                {
                    "status": "dry_run_ok",
                    "pid": runtime["pid"],
                    "version": runtime["product_version"],
                    "target_count": len(messages),
                    "content": content_metadata,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        return 0

    specs = []
    for item in ([] if args.health_only else messages):
        json_bytes = json.dumps(item["json"], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        specs.append(
            {
                "index": item["index"],
                "messageId": item["message_id"],
                "expectedKind": item["target_kind"],
                "expectedSender": item["json"]["senderID"],
                "expectedRecipient": item["json"].get("recverID"),
                "expectedSession": item["json"].get("sessionID"),
                "expectedMessageLength": item["json"]["msgLen"] + 1,
                "jsonHex": json_bytes.hex(),
            }
        )
    source = SCRIPT.read_text(encoding="utf-8").replace(
        "__MESSAGE_SPECS__", json.dumps(specs, ensure_ascii=True, separators=(",", ":"))
    )
    log_path = _log_path()
    log_offset = log_path.stat().st_size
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
                {"status": "health_ok", "pid": runtime["pid"], "version": runtime["product_version"], "output": str(runtime_trace)},
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        return 0

    runtime_checks = _validate_runtime(records, messages)
    expected_ids = {str(item["message_id"]) for item in messages}
    build_results = _wait_for_builds(log_path, log_offset, expected_ids, args.ack_timeout)
    if any(values != [message_id] for message_id, values in build_results.items()):
        raise SendVerificationError("三个精确消息 ID 未各自取得唯一的 buildSendMsgReq 记录")
    ack_results = _wait_for_acks(log_path, log_offset, expected_ids, args.ack_timeout)
    if any(values != [0] for values in ack_results.values()):
        raise SendVerificationError("三个精确消息 ID 未各自取得唯一的 SendMsgAck result:0")

    evidence = {
        "status": "ok",
        "sent_at": datetime.now().isoformat(timespec="seconds"),
        "runtime": runtime,
        "content": content_metadata,
        "id_state": id_state,
        "targets": safe_targets,
        "runtime_checks": runtime_checks,
        "build_results": build_results,
        "ack_results": ack_results,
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
                "target_count": len(messages),
                "ack_result_0_count": sum(values == [0] for values in ack_results.values()),
                "output": str(output),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
