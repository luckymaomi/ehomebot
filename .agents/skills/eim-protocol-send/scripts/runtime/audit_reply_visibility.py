"""只读采集预览缺失的 Runtime、消息 ID、客户端日志和数据库证据。"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime
import json
from pathlib import Path
import sys
import time
import uuid


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "channels").is_dir())
sys.path.insert(0, str(ROOT / "src"))


def _json_default(value):
    if isinstance(value, bytes):
        return {"encoding": "base64", "bytes": base64.b64encode(value).decode("ascii")}
    raise TypeError(type(value).__name__)


def _records(raw: bytes):
    records, missing = [], []
    for index, line in enumerate(raw.decode("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except ValueError:
            missing.append({"line": index, "raw": line, "reason": "invalid_or_incomplete_json"})
    return records, missing


def analyze(records):
    commands = {}
    for record in records:
        if record.get("event") == "message_received" and record.get("origin") == "operator":
            commands.setdefault(str(record.get("message_id") or ""), []).append(record)
    collisions = []
    for receipt in records:
        identifier = str(receipt.get("remote_message_id") or "")
        if receipt.get("event") != "delivery_settled" or receipt.get("state") != "sent":
            continue
        for command in commands.get(identifier, []):
            related = [record for record in records if receipt.get("delivery_id") in record.get("delivery_ids", [])]
            context = [record for record in records if abs(
                datetime.fromisoformat(str(record["timestamp"])).timestamp()
                - datetime.fromisoformat(str(command["timestamp"])).timestamp()
            ) <= 2]
            collisions.append({"message_id": identifier, "command": command, "receipt": receipt,
                               "related_replies": related, "full_context": context})
    return {"record_count": len(records), "collisions": collisions,
            "message_observations": [record for record in records if record.get("event") == "channel_message_observed"],
            "deliveries": [record for record in records if record.get("event") == "delivery_settled"],
            "lock_confirmed_events": [record for record in records if record.get("event") == "lock_confirmed"]}


def follow(duration, *, clock=time.monotonic, wait=time.sleep):
    deadline = clock() + duration
    try:
        while clock() < deadline:
            wait(min(0.5, max(0, deadline - clock())))
    except KeyboardInterrupt:
        return True
    return False


def self_check():
    records = [
        {"timestamp": "2026-12-08T00:00:00+00:00", "event": "message_received", "origin": "operator", "message_id": "100", "text": "synthetic-command"},
        {"timestamp": "2026-12-08T00:00:01+00:00", "event": "reply_generated", "delivery_ids": ["d"], "text": "synthetic-reply"},
        {"timestamp": "2026-12-08T00:00:02+00:00", "event": "delivery_settled", "state": "sent", "delivery_id": "d", "remote_message_id": "100"},
    ]
    report = analyze(records)
    assert len(report["collisions"]) == 1
    assert report["collisions"][0]["related_replies"][0]["text"] == "synthetic-reply"
    assert len(report["collisions"][0]["full_context"]) == 3
    parsed, missing = _records(b'{"event":"sample"}\n{')
    assert len(parsed) == len(missing) == 1
    assert _json_default(b"sample")["encoding"] == "base64"
    def interrupted(_seconds):
        raise KeyboardInterrupt
    assert follow(1, clock=lambda: 0, wait=interrupted) is True
    print("SELF_CHECK_PASS: read-only audit; no attach, no send, no Runtime startup.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--runtime-log", type=Path, help="默认选取最近更新的本机 Runtime 日志")
    parser.add_argument("--follow-seconds", type=float, default=0, help="owner 自行运行时可先采集指定秒数；0 为只分析现有证据")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--resume", type=Path, help="补完已有采集目录，保留 runtime-before；默认不再等待")
    args = parser.parse_args(argv)
    if args.self_check:
        self_check()
        return 0
    if not 0 <= args.follow_seconds <= 600:
        parser.error("--follow-seconds 必须为 0 到 600")
    candidates = list((ROOT / ".ehomebot" / "logs").glob("*.ndjson"))
    runtime_log = args.runtime_log or (max(candidates, key=lambda path: path.stat().st_mtime) if candidates else None)
    if runtime_log is None or not runtime_log.is_file():
        parser.error("未找到 Runtime 日志")
    research = (ROOT / "research-output").resolve()
    if args.resume and args.output:
        parser.error("--resume 与 --output 不能同时使用")
    output = (args.resume or args.output or research / f"reply-visibility-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}").resolve()
    if research not in output.parents:
        parser.error("输出目录必须位于 research-output 下")
    if args.resume:
        if not (output / "runtime-before.ndjson").is_file():
            parser.error("--resume 目录缺少 runtime-before.ndjson")
    else:
        output.mkdir(parents=True, exist_ok=False)
        (output / "runtime-before.ndjson").write_bytes(runtime_log.read_bytes())
    interrupted = False
    if args.follow_seconds:
        print(f"READ_ONLY_CAPTURE_STARTED: {args.follow_seconds:g}s; output={output}", flush=True)
        interrupted = follow(args.follow_seconds)
    raw = runtime_log.read_bytes()
    (output / "runtime-complete.ndjson").write_bytes(raw)
    records, missing = _records(raw)
    report = analyze(records)
    baseline, baseline_missing = _records((output / "runtime-before.ndjson").read_bytes())
    missing.extend(baseline_missing)
    window = records[len(baseline):]
    report.update({"runtime_log": str(runtime_log.resolve()), "missing": missing,
                   "interrupted": interrupted, "resumed": bool(args.resume), "capture_window": analyze(window)})
    try:
        from history.eim.snapshot import connect_snapshot, discover_account_root

        account_root = discover_account_root()
        report["account_root"] = str(account_root)
        database = connect_snapshot(account_root / "db" / "msg.db")
        try:
            identifiers = {str(record.get("message_id") or "") for record in records if record.get("event") == "message_received"}
            identifiers.update(str(record.get("remote_message_id") or "") for record in report["deliveries"])
            identifiers.discard("")
            report["message_rows"] = {
                identifier: [dict(row) for row in database.execute(
                    "SELECT * FROM t_msg_records WHERE CAST(msgid_ AS TEXT)=?", (identifier,),
                )]
                for identifier in identifiers
            }
        finally:
            database.close()
        client_log = account_root.parent / "log" / f"{datetime.now():%Y%m%d}.log"
        report["client_log"] = str(client_log)
        if client_log.is_file():
            (output / "client-complete.log").write_bytes(client_log.read_bytes())
        else:
            missing.append({"field": "client_log", "reason": "not_found"})
    except Exception as exc:
        missing.append({"field": "client_database_or_log", "reason": str(exc)})
    report_path = output / "report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=_json_default) + "\n", encoding="utf-8")
    print(f"AUDIT_COMPLETE: collisions={len(report['collisions'])}; missing={len(missing)}; output={output}")
    print(json.dumps({"new_records": len(window), "new_messages": len(report["capture_window"]["message_observations"]),
                      "new_deliveries": len(report["capture_window"]["deliveries"]), "interrupted": interrupted}, ensure_ascii=False))
    for index, collision in enumerate(report["collisions"], 1):
        contexts = collision["full_context"]
        raw_sources = [r for r in contexts if r.get("event") == "channel_status" and r.get("state") in {"message_notice", "outbound_message"}]
        print(json.dumps({"collision": index, "source_session_types": [r.get("session_type") for r in raw_sources],
                          "source_events": [r.get("state") for r in raw_sources],
                          "database_rows": len(report.get("message_rows", {}).get(collision["message_id"], []))}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
