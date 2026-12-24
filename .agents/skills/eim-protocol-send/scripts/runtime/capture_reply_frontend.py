"""owner 运行的文本发送对照采集：完整 JSON、SENDMSG、ACK、数据库；不发送、不启动机器人。"""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from threading import Event, Lock
import uuid


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "channels").is_dir())
sys.path.insert(0, str(ROOT / "src"))

from audit_reply_visibility import analyze, follow, _json_default, _records


BOT_MAIN_PATTERN = re.compile(r'(^|[\\/\s"])main\.py(?=[\s"]|$)', re.IGNORECASE)


def environment():
    command = r'''Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('eIM.exe','python.exe','pythonw.exe') } | Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress'''
    result = subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, encoding="utf-8", check=True)
    records = json.loads(result.stdout) if result.stdout.strip() else []
    records = records if isinstance(records, list) else [records]
    return {"eim_pids": [int(r["ProcessId"]) for r in records if r["Name"].lower() == "eim.exe"],
            "bot_pids": [int(r["ProcessId"]) for r in records
                         if r["Name"].lower() in {"python.exe", "pythonw.exe"}
                         and BOT_MAIN_PATTERN.search(r.get("CommandLine") or "")]}


def self_check():
    script = Path(__file__).with_suffix(".js").read_text(encoding="utf-8")
    assert "capture_ready" in script and "sendmsg_json" in script and "sendmsg_structure" in script
    for command in ('python -X utf8 main.py', 'python "C:\\repo\\main.py"', 'python C:/repo/main.py --check'):
        assert BOT_MAIN_PATTERN.search(command), command
    def interrupted(_seconds):
        raise KeyboardInterrupt
    assert follow(1, clock=lambda: 0, wait=interrupted)
    records, missing = _records(b'{"event":"delivery_settled","state":"sent","remote_message_id":"1"}')
    assert not missing and len(analyze(records)["deliveries"]) == 1
    print("SELF_CHECK_PASS: process matching, interrupt cleanup and offline parsing; no attach, no send.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--check-environment", action="store_true")
    parser.add_argument("--validate-only", action="store_true", help="只附加验证探针可加载，随后立即卸载；不等待人工、不采集窗口")
    parser.add_argument("--duration", type=float, default=120)
    args = parser.parse_args(argv)
    if args.self_check:
        self_check()
        return 0
    if not 1 <= args.duration <= 600:
        parser.error("--duration 必须为 1 到 600 秒")
    state = environment()
    print(json.dumps(state), flush=True)
    if args.validate_only:
        if len(state["eim_pids"]) != 1:
            parser.error("验证需要唯一 eIM.exe")
        import frida
        ready, diagnostics = Event(), []
        session = frida.attach(state["eim_pids"][0])
        script = None
        try:
            script = session.create_script(Path(__file__).with_suffix(".js").read_text(encoding="utf-8"))
            def on_validation(message, _data):
                diagnostics.append(message)
                if message.get("payload", {}).get("event") == "capture_ready":
                    ready.set()
            script.on("message", on_validation)
            script.load()
            if not ready.wait(2) or any(item.get("type") == "error" for item in diagnostics):
                print(json.dumps(diagnostics, ensure_ascii=False))
                return 1
            print("VALIDATE_PASS：发送与本地显示日志探针已加载并就绪，立即卸载；未等待人工、未发送。")
            return 0
        finally:
            if script is not None:
                script.unload()
            session.detach()
    if len(state["eim_pids"]) != 1 or len(state["bot_pids"]) != 1:
        print("NOT_READY：请先登录唯一 E 家客户端，并在另一终端启动 python -X utf8 main.py。未启动采集。")
        return 2
    if args.check_environment:
        print("ENVIRONMENT_READY：只检查进程，未附加或采集。")
        return 0

    import frida
    from history.eim.snapshot import connect_snapshot, discover_account_root

    logs = list((ROOT / ".ehomebot" / "logs").glob("*.ndjson"))
    if not logs:
        parser.error("缺少 Runtime 日志，请等待机器人就绪")
    runtime_log = max(logs, key=lambda path: path.stat().st_mtime)
    root = discover_account_root()
    client_log = root.parent / "log" / f"{datetime.now():%Y%m%d}.log"
    output = ROOT / "research-output" / f"reply-frontend-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}"
    output.mkdir(parents=True)
    before = runtime_log.read_bytes()
    (output / "runtime-before.ndjson").write_bytes(before)
    if client_log.is_file():
        (output / "client-before.log").write_bytes(client_log.read_bytes())
    ready, guard = Event(), Lock()
    records, errors = [], []
    stream = (output / "frida-events.ndjson").open("w", encoding="utf-8")
    session = script = None
    interrupted = False

    def receive(message, data):
        with guard:
            if message.get("type") == "error":
                errors.append(message)
                stream.write(json.dumps(message, ensure_ascii=False) + "\n")
                stream.flush()
                print(f"CAPTURE_ERROR：{message.get('description', '脚本错误')}；完整错误已保存。", flush=True)
                return
            if message.get("type") != "send":
                return
            payload = dict(message["payload"])
            if data:
                name = f"sendmsg-{len(records):05d}.bin"
                (output / name).write_bytes(data)
                payload.update({"binary_file": name, "binary_sha256": hashlib.sha256(data).hexdigest(), "binary_length": len(data)})
            records.append(payload)
            stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
            stream.flush()
            if payload.get("event") == "capture_ready":
                ready.set()

    try:
        session = frida.attach(state["eim_pids"][0])
        script = session.create_script(Path(__file__).with_suffix(".js").read_text(encoding="utf-8"))
        script.on("message", receive)
        script.load()
        if not ready.wait(5):
            raise RuntimeError("探针未就绪，禁止开始人工发送；详情见采集目录")
        print(f"CAPTURE_READY：只读采集 {args.duration:g} 秒；Ctrl+C 可提前结束并保存；output={output}", flush=True)
        interrupted = follow(args.duration)
    except KeyboardInterrupt:
        interrupted = True
    except Exception as exc:
        errors.append({"capture_failure": str(exc)})
    finally:
        if script is not None:
            try:
                script.unload()
            except Exception as exc:
                errors.append({"unload": str(exc)})
        if session is not None:
            try:
                session.detach()
            except Exception as exc:
                errors.append({"detach": str(exc)})
        with guard:
            stream.close()
        after = runtime_log.read_bytes()
        (output / "runtime-complete.ndjson").write_bytes(after)
        if client_log.is_file():
            (output / "client-complete.log").write_bytes(client_log.read_bytes())
        runtime_records, missing = _records(after)
        identifiers = {str(r["decoded"]["message_id"]) for r in records if isinstance(r.get("decoded"), dict)}
        message_rows = {}
        try:
            db = connect_snapshot(root / "db" / "msg.db")
            try:
                for identifier in identifiers:
                    message_rows[identifier] = [dict(row) for row in db.execute(
                        "SELECT * FROM t_msg_records WHERE CAST(msgid_ AS TEXT)=?", (identifier,),
                    )]
            finally:
                db.close()
        except Exception as exc:
            missing.append({"field": "message_database", "reason": str(exc)})
        report = {"environment": state, "interrupted": interrupted, "records": records, "errors": errors,
                  "runtime": analyze(runtime_records), "message_rows": message_rows, "missing": missing}
        (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=_json_default) + "\n", encoding="utf-8")
        print(f"CAPTURE_SAVED：json_calls={sum(r.get('event') == 'sendmsg_json' for r in records)}; structures={len(identifiers)}; frontend_logs={sum(r.get('event') == 'frontend_log' for r in records)}; local_sends={sum(r.get('event') == 'local_send_request' for r in records)}; local_displays={sum(r.get('event') == 'local_display' for r in records)}; data_requests={sum(r.get('event') == 'data_access_request' for r in records)}; missing={sum(r.get('event') == 'capture_missing' for r in records)}; errors={len(errors)}; output={output}", flush=True)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
