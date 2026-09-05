"""采集当前账号从手机端发送到指定群聊的 MSGNOTICE 同步事件。"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history" / "eim").is_dir())
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from history.eim.directory import ConversationDirectory  # noqa: E402
from history.eim.snapshot import connect_snapshot, discover_account_root  # noqa: E402

from capture_mobile_sync import resolve_pid, validate_output  # noqa: E402


SCRIPT = Path(__file__).with_name("capture_mobile_sync.js")
RESEARCH_OUTPUT = (ROOT / "research-output").resolve()


@dataclass(frozen=True, slots=True)
class GroupTarget:
    account_root: Path
    current_user_id: str
    group_id: str
    group_name: str


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group-name", help="当前账号中的目标群名称，必须唯一精确匹配")
    parser.add_argument("--pid", type=int, help="指定当前 eIM.exe PID；默认自动发现唯一进程")
    parser.add_argument("--output-dir", type=Path, help="采集目录；必须位于 research-output")
    parser.add_argument("--wait-seconds", type=float, default=30.0, help="等待 eIM.exe 的秒数")
    parser.add_argument("--settle-seconds", type=float, default=2.0, help="停止采集后等待数据库落盘的秒数")
    parser.add_argument("--expected-samples", type=int, default=4, help="预期目标群样本数")
    parser.add_argument("--check", action="store_true", help="只检查脚本、共享探针和脱敏逻辑")
    args = parser.parse_args(argv)
    if not args.check and not str(args.group_name or "").strip():
        parser.error("运行采集时必须提供 --group-name")
    return args


def resolve_group_target(group_name: str) -> GroupTarget:
    account_root = discover_account_root()
    _account_name, current_user_id, conversations = ConversationDirectory(account_root).load()
    expected = group_name.strip()
    matches = [
        item
        for item in conversations
        if item.conversation_type == "group" and item.conversation_title == expected
    ]
    if len(matches) != 1:
        raise RuntimeError(f"目标群名称必须唯一精确匹配，当前匹配 {len(matches)} 个")
    target = matches[0]
    return GroupTarget(account_root, str(current_user_id), str(target.conversation_id), target.conversation_title)


def database_rows(account_root: Path, message_ids: list[str]) -> list[dict[str, object]]:
    if not message_ids:
        return []
    database = connect_snapshot(account_root / "db" / "msg.db")
    try:
        placeholders = ",".join("?" for _ in message_ids)
        rows = database.execute(
            "SELECT CAST(msgid_ AS TEXT) AS message_id, CAST(sid_ AS TEXT) AS session_id, "
            "CAST(uid_ AS TEXT) AS user_id, sessionType AS session_type, roleType AS role_type, "
            "msgType AS message_type, msgTime AS message_time, CAST(senderID AS TEXT) AS sender_id, "
            "senderRoleType AS sender_role_type, CAST(senderRoleID AS TEXT) AS sender_role_id, "
            "msgSendType AS send_type "
            f"FROM t_msg_records WHERE CAST(msgid_ AS TEXT) IN ({placeholders}) ORDER BY msgTime, msgid_",
            tuple(message_ids),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        database.close()


def _digest(value: object) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()[:16]


def sanitized_sample(
    record: dict[str, object],
    row: dict[str, object] | None,
    target: GroupTarget,
) -> dict[str, object]:
    current_user_id = target.current_user_id
    group_id = target.group_id
    raw_session_id = str(record.get("raw_session_id") or "")
    body_text = str(record.get("body_text") or "")
    database = None
    target_match = False
    if row is not None:
        target_match = (
            int(row.get("session_type") or -1) == 1
            and str(row.get("session_id") or "") == group_id
            and str(row.get("sender_id") or "") == current_user_id
        )
        database = {
            "session_type": row.get("session_type"),
            "message_type": row.get("message_type"),
            "send_type": row.get("send_type"),
            "session_id_matches_group": str(row.get("session_id") or "") == group_id,
            "sender_is_current_account": str(row.get("sender_id") or "") == current_user_id,
            "sender_role_is_current_account": str(row.get("sender_role_id") or "") == current_user_id,
        }
    return {
        "message_id_sha256": _digest(record.get("message_id")),
        "target_match": target_match,
        "raw": {
            "session_type": record.get("raw_session_type"),
            "message_type": record.get("message_type"),
            "message_length": record.get("message_length"),
            "sender_is_current_account": str(record.get("sender_id") or "") == current_user_id,
            "receiver_is_current_account": str(record.get("receiver_id") or "") == current_user_id,
            "sender_role_is_current_account": str(record.get("sender_role_id") or "") == current_user_id,
            "receiver_role_is_current_account": str(record.get("receiver_role_id") or "") == current_user_id,
            "session_id_matches_group": raw_session_id == group_id,
            "session_id_is_empty": raw_session_id in {"", "hex:"},
            "sender_role_id_matches_group": str(record.get("sender_role_id") or "") == group_id,
            "receiver_role_id_matches_group": str(record.get("receiver_role_id") or "") == group_id,
            "sender_role_type": record.get("sender_role_type"),
            "receiver_role_type": record.get("receiver_role_type"),
            "body_text_present": bool(body_text),
            "body_text_sha256": _digest(body_text) if body_text else "",
        },
        "database": database,
    }


def self_check(group_name: str = "") -> int:
    source = SCRIPT.read_text(encoding="utf-8")
    required = ("MSGNOTICE::ntoh", "STRUCT_SIZE = 0x758", "mobile_sync_sample", "read_only: true")
    missing = [item for item in required if item not in source]
    if missing:
        raise RuntimeError("共享采集探针缺少必要合同：" + ", ".join(missing))
    target = GroupTarget(Path("account"), "100", "group-id", "测试群")
    sample = sanitized_sample(
        {
            "message_id": "1",
            "raw_session_type": 3,
            "message_type": 0,
            "sender_id": "100",
            "receiver_id": "100",
            "sender_role_id": "100",
            "receiver_role_id": "200",
            "raw_session_id": "group-id",
            "body_text": "sample",
        },
        {"session_type": 1, "session_id": "group-id", "sender_id": "100", "sender_role_id": "100"},
        target,
    )
    if not sample["target_match"] or not sample["raw"]["session_id_matches_group"]:
        raise RuntimeError("群聊目标匹配自检失败")
    result = {
        "status": "ok",
        "collector": str(Path(__file__)),
        "probe": str(SCRIPT),
        "frida": frida.__version__,
    }
    if group_name.strip():
        resolved = resolve_group_target(group_name)
        result["target_group"] = resolved.group_name
        result["target_group_id_sha256"] = _digest(resolved.group_id)
    print(json.dumps(result, ensure_ascii=False))
    return 0


def collect(args: argparse.Namespace, target: GroupTarget) -> int:
    output = validate_output(
        args.output_dir
        or RESEARCH_OUTPUT / f"mobile-group-sync-{datetime.now():%Y%m%d-%H%M%S}"
    )
    output.mkdir(parents=True, exist_ok=False)
    events_path = output / "events.ndjson"
    summary_path = output / "summary.json"
    device = frida.get_local_device()
    pid = resolve_pid(device, args.pid, args.wait_seconds)
    session = device.attach(pid)
    script = session.create_script(SCRIPT.read_text(encoding="utf-8"))
    records: list[dict[str, object]] = []
    errors: list[str] = []

    with events_path.open("x", encoding="utf-8", newline="\n") as stream:
        def on_message(message: dict[str, object], data: bytes | None) -> None:
            if message.get("type") == "error":
                detail = str(message.get("stack") or message)
                errors.append(detail)
                print(f"[采集错误] {detail}", flush=True)
                return
            payload = message.get("payload")
            if message.get("type") != "send" or not isinstance(payload, dict):
                return
            record = {str(key): value for key, value in payload.items()}
            if data:
                index = sum(item.get("event") == "mobile_sync_sample" for item in records) + 1
                message_id = str(record.get("message_id") or "unknown")
                snapshot = output / f"{index:03d}-{message_id}.bin"
                snapshot.write_bytes(data)
                record["snapshot_file"] = snapshot.name
                record["snapshot_sha256"] = hashlib.sha256(data).hexdigest()
            records.append(record)
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()
            event = record.get("event")
            if event == "mobile_sync_ready":
                print(f"[采集就绪] 已附加 eIM.exe PID {pid}，等待手机端群聊样本。", flush=True)
            elif event == "mobile_sync_sample":
                sample_count = sum(item.get("event") == "mobile_sync_sample" for item in records)
                print(
                    f"[捕获候选 {sample_count:02d}] "
                    f"sessionType={record.get('raw_session_type')} "
                    f"msgType={record.get('message_type')} "
                    f"bodyLength={record.get('message_length')}",
                    flush=True,
                )
            elif event == "mobile_sync_diagnostic":
                print(f"[采集诊断] {record.get('error')}", flush=True)

        script.on("message", on_message)
        try:
            script.load()
            print(f"[目标群] {target.group_name}（已唯一识别）", flush=True)
            print(f"[输出目录] {output}", flush=True)
            print("[采集中] 请从同账号手机依次发送文字、图片、语音和视频，完成后按 Ctrl+C。", flush=True)
            try:
                while True:
                    time.sleep(1.0)
            except KeyboardInterrupt:
                pass
        finally:
            try:
                script.unload()
            finally:
                session.detach()

    if args.settle_seconds:
        time.sleep(args.settle_seconds)
    samples = [item for item in records if item.get("event") == "mobile_sync_sample"]
    message_ids = [str(item["message_id"]) for item in samples if str(item.get("message_id") or "0") != "0"]
    try:
        rows = database_rows(target.account_root, message_ids)
        database_error = ""
    except Exception as exc:
        rows = []
        database_error = str(exc)
    rows_by_id = {str(row["message_id"]): row for row in rows}
    correlations = [
        sanitized_sample(sample, rows_by_id.get(str(sample.get("message_id") or "")), target)
        for sample in samples
    ]
    matched = [item for item in correlations if item["target_match"]]
    matched_raw_types = Counter(str(item["raw"]["session_type"]) for item in matched)
    matched_message_types = Counter(str(item["raw"]["message_type"]) for item in matched)
    status = "ok" if len(matched) >= args.expected_samples and not errors and not database_error else "incomplete"
    summary = {
        "status": status,
        "target_group": target.group_name,
        "target_group_id_sha256": _digest(target.group_id),
        "expected_samples": args.expected_samples,
        "captured_candidates": len(samples),
        "database_rows": len(rows),
        "matched_samples": len(matched),
        "matched_raw_session_types": dict(matched_raw_types),
        "matched_raw_message_types": dict(matched_message_types),
        "correlations": correlations,
        "database_error": database_error,
        "errors": errors,
        "events": events_path.name,
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[采集完成] 目标群样本 {len(matched)}/{args.expected_samples}；"
        f"候选 {len(samples)} 条；数据库对账 {len(rows)} 条；错误 {len(errors)} 条。",
        flush=True,
    )
    print(f"[脱敏汇总] {summary_path}", flush=True)
    return 0 if status == "ok" else 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.check:
        return self_check(str(args.group_name or ""))
    if args.wait_seconds <= 0:
        raise SystemExit("--wait-seconds 必须大于零")
    if args.settle_seconds < 0:
        raise SystemExit("--settle-seconds 不能小于零")
    if args.expected_samples <= 0:
        raise SystemExit("--expected-samples 必须大于零")
    target = resolve_group_target(str(args.group_name))
    return collect(args, target)


if __name__ == "__main__":
    raise SystemExit(main())
