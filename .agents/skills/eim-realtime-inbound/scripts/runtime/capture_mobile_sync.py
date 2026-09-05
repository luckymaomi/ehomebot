"""采集手机端消息同步到 eIM 的 MSGNOTICE 结构并进行本地数据库对账。"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import frida


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history" / "eim").is_dir())
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from history.eim.snapshot import connect_snapshot, discover_account_root  # noqa: E402


SCRIPT = Path(__file__).with_suffix(".js")
RESEARCH_OUTPUT = (ROOT / "research-output").resolve()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, help="指定当前 eIM.exe PID；默认自动发现唯一进程")
    parser.add_argument("--output-dir", type=Path, help="采集目录；必须位于 research-output")
    parser.add_argument("--wait-seconds", type=float, default=30.0, help="等待 eIM.exe 的秒数")
    parser.add_argument("--check", action="store_true", help="只检查采集脚本和依赖")
    return parser.parse_args()


def validate_output(path: Path) -> Path:
    resolved = path.resolve()
    if resolved == RESEARCH_OUTPUT or RESEARCH_OUTPUT not in resolved.parents:
        raise ValueError("采集目录必须是 research-output 的子目录")
    return resolved


def resolve_pid(device: frida.core.Device, requested: int | None, wait_seconds: float) -> int:
    deadline = time.monotonic() + wait_seconds
    while True:
        matches = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
        if requested is not None:
            matches = [item for item in matches if int(item.pid) == requested]
        if len(matches) == 1:
            return int(matches[0].pid)
        if len(matches) > 1:
            raise RuntimeError(f"需要唯一 eIM.exe，当前找到 {len(matches)} 个")
        if time.monotonic() >= deadline:
            raise RuntimeError("没有找到已登录的 eIM.exe")
        time.sleep(0.5)


def database_rows(message_ids: list[str]) -> list[dict[str, object]]:
    if not message_ids:
        return []
    account_root = discover_account_root()
    database = connect_snapshot(account_root / "db" / "msg.db")
    try:
        placeholders = ",".join("?" for _ in message_ids)
        rows = database.execute(
            "SELECT CAST(msgid_ AS TEXT) AS message_id, CAST(sid_ AS TEXT) AS session_id, "
            "sessionType AS session_type, msgType AS message_type, msgTime AS message_time, "
            "CAST(senderID AS TEXT) AS sender_id, msgSendType AS send_type, searchText AS text "
            f"FROM t_msg_records WHERE CAST(msgid_ AS TEXT) IN ({placeholders}) ORDER BY msgTime, msgid_",
            tuple(message_ids),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        database.close()


def self_check() -> int:
    source = SCRIPT.read_text(encoding="utf-8")
    required = ("MSGNOTICE::ntoh", "STRUCT_SIZE = 0x758", "mobile_sync_sample", "read_only: true")
    missing = [item for item in required if item not in source]
    if missing:
        raise RuntimeError("采集脚本缺少必要合同：" + ", ".join(missing))
    print(json.dumps({"status": "ok", "script": str(SCRIPT), "frida": frida.__version__}, ensure_ascii=False))
    return 0


def main() -> int:
    args = parse_args()
    if args.check:
        return self_check()
    if args.wait_seconds <= 0:
        raise SystemExit("--wait-seconds 必须大于零")

    output = validate_output(
        args.output_dir
        or RESEARCH_OUTPUT / f"mobile-sync-{datetime.now():%Y%m%d-%H%M%S}"
    )
    output.mkdir(parents=True, exist_ok=False)
    events_path = output / "events.ndjson"
    summary_path = output / "summary.json"
    device = frida.get_local_device()
    pid = resolve_pid(device, args.pid, args.wait_seconds)
    session = device.attach(pid)
    script = session.create_script(SCRIPT.read_text(encoding="utf-8"))
    stopped = threading.Event()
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
                print(f"[采集就绪] 已附加 eIM.exe PID {pid}，请按指定顺序从手机端发送样本。", flush=True)
            elif event == "mobile_sync_sample":
                text = str(record.get("body_text") or "").replace("\r", " ").replace("\n", " ")[:80]
                print(
                    f"[捕获 {len([item for item in records if item.get('event') == 'mobile_sync_sample']):02d}] "
                    f"sessionType={record.get('raw_session_type')} msgType={record.get('message_type')} "
                    f"sender={record.get('sender_id')} receiver={record.get('receiver_id')} "
                    f"messageID={record.get('message_id')} text={text!r}",
                    flush=True,
                )
            elif event == "mobile_sync_diagnostic":
                print(f"[采集诊断] {record.get('error')}", flush=True)

        script.on("message", on_message)
        try:
            script.load()
            print(f"[输出目录] {output}", flush=True)
            print("[采集中] 完成全部样本后按 Ctrl+C。", flush=True)
            try:
                while not stopped.wait(1.0):
                    pass
            except KeyboardInterrupt:
                pass
        finally:
            try:
                script.unload()
            finally:
                session.detach()

    samples = [item for item in records if item.get("event") == "mobile_sync_sample"]
    message_ids = [str(item["message_id"]) for item in samples if str(item.get("message_id") or "0") != "0"]
    try:
        correlated = database_rows(message_ids)
        database_error = ""
    except Exception as exc:
        correlated = []
        database_error = str(exc)
    summary = {
        "status": "ok" if samples and not errors else "incomplete",
        "pid": pid,
        "sample_count": len(samples),
        "raw_session_types": dict(Counter(str(item.get("raw_session_type")) for item in samples)),
        "message_types": dict(Counter(str(item.get("message_type")) for item in samples)),
        "database_rows": correlated,
        "database_error": database_error,
        "errors": errors,
        "events": events_path.name,
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[采集完成] 样本 {len(samples)} 条；数据库对账 {len(correlated)} 条；汇总：{summary_path}", flush=True)
    return 0 if samples and not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
