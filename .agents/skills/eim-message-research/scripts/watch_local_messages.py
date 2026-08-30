"""Poll the current eIM account's local SQLite/WAL snapshots for new messages.

This watcher never opens the live database for writing and never calls a network
or client-control API. It is intended for short-lived, owner-controlled local
tests and writes sensitive normalized records only to an explicitly external
path or to the Git-ignored research-output directory.
"""

import argparse
import base64
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from eim_sqlite_snapshot import (
    SnapshotError,
    connect_snapshot,
    discover_account_root,
    source_state,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
RESEARCH_OUTPUT_ROOT = (REPOSITORY_ROOT / "research-output").resolve()
LOCAL_TIMEZONE = timezone(timedelta(hours=8))
LOGIN_TEXT_BASE64 = "55m75b2V"
LOGOUT_MESSAGE_BASE64 = "5qOA5rWL5Yiw6YCA5Ye655m75b2V77yM5bey5YGc5q2i"


class LoggedOutError(RuntimeError):
    pass


class AccountChangedError(RuntimeError):
    pass


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def sensitive_output_path_allowed(path):
    if path == REPOSITORY_ROOT:
        return False
    if REPOSITORY_ROOT not in path.parents:
        return True
    return path == RESEARCH_OUTPUT_ROOT or RESEARCH_OUTPUT_ROOT in path.parents


def assert_eim_logged_in():
    command = (
        "$p=Get-Process -Name eIM -ErrorAction SilentlyContinue;"
        f"$t=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{LOGIN_TEXT_BASE64}'));"
        "if($null -eq $p -or $p.MainWindowTitle.Contains($t)){exit 2}"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", command],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        raise LoggedOutError


def readable_text(content, search_text):
    try:
        values = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        return search_text or content or ""
    if not isinstance(values, list):
        return search_text or content or ""
    parts = []
    for value in values:
        if isinstance(value, dict) and isinstance(value.get("content"), str):
            parts.append(value["content"])
    return "".join(parts) or search_text or ""


def load_context(contact_db, message_db):
    sessions = {}
    sessions_by_id = {}
    for row in contact_db.execute("SELECT sid_, uid_, type, title FROM t_session"):
        item = {"type": row["type"], "title": row["title"] or ""}
        sessions[(str(row["sid_"]), str(row["uid_"]))] = item
        sessions_by_id.setdefault(str(row["sid_"]), item)
    employees = {
        str(row["eid_"]): row["name"] or ""
        for row in contact_db.execute("SELECT eid_, name FROM t_emps")
    }
    group_names = {
        (str(row["sid_"]), str(row["eid_"])): row["nick_name"] or ""
        for row in contact_db.execute("SELECT sid_, eid_, nick_name FROM t_session_emp")
    }
    return sessions, sessions_by_id, employees, group_names


def build_query(args, cursor, conversation_ids=None):
    clauses = ["msgTime >= ?"]
    parameters = [max(0, cursor - args.overlap_seconds)]
    if args.conversation_id:
        clauses.append("CAST(sid_ AS TEXT) = ?")
        parameters.append(args.conversation_id)
    elif conversation_ids is not None:
        if not conversation_ids:
            clauses.append("0")
        else:
            placeholders = ",".join("?" for _item in conversation_ids)
            clauses.append(f"CAST(sid_ AS TEXT) IN ({placeholders})")
            parameters.extend(sorted(conversation_ids))
    if args.contains:
        clauses.append("searchText LIKE ?")
        parameters.append(f"%{args.contains}%")
    where = " AND ".join(clauses)
    parameters.append(args.batch_size)
    return (
        "SELECT msgid_, uid_, sid_, sessionType, roleType, msgType, msgTime, "
        "senderID, senderRoleType, senderRoleID, msgSendType, searchText, msgContent "
        f"FROM t_msg_records WHERE {where} "
        "ORDER BY msgTime ASC, CAST(msgid_ AS INTEGER) ASC LIMIT ?",
        parameters,
    )


def latest_cursor(message_db, args, conversation_ids=None):
    clauses = []
    parameters = []
    if args.conversation_id:
        clauses.append("CAST(sid_ AS TEXT) = ?")
        parameters.append(args.conversation_id)
    elif conversation_ids is not None:
        if not conversation_ids:
            clauses.append("0")
        else:
            placeholders = ",".join("?" for _item in conversation_ids)
            clauses.append(f"CAST(sid_ AS TEXT) IN ({placeholders})")
            parameters.extend(sorted(conversation_ids))
    if args.contains:
        clauses.append("searchText LIKE ?")
        parameters.append(f"%{args.contains}%")
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    row = message_db.execute(
        "SELECT msgTime FROM t_msg_records"
        + where
        + " ORDER BY msgTime DESC, CAST(msgid_ AS INTEGER) DESC LIMIT 1",
        parameters,
    ).fetchone()
    return int(row["msgTime"]) if row else 0


def normalize(row, sessions, sessions_by_id, employees, group_names):
    sid = str(row["sid_"])
    uid = str(row["uid_"])
    sender_id = str(row["senderID"])
    session = sessions.get((sid, uid)) or sessions_by_id.get(sid) or {}
    is_group = int(row["sessionType"]) == 1
    title = session.get("title", "")
    if not title and not is_group:
        title = employees.get(sid, "")
    sender_name = group_names.get((sid, sender_id), "") if is_group else ""
    if not sender_name:
        sender_name = employees.get(sender_id, "")
    return {
        "conversation_type": "group" if is_group else "personal",
        "conversation_id": sid,
        "conversation_title": title,
        "sender_id": sender_id,
        "sender_name": sender_name,
        "sent_at": datetime.fromtimestamp(
            int(row["msgTime"]), LOCAL_TIMEZONE
        ).isoformat(),
        "message_id": str(row["msgid_"]),
        "message_type": int(row["msgType"]),
        "text": readable_text(row["msgContent"], row["searchText"]),
    }


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--overlap-seconds", type=int, default=5)
    parser.add_argument("--conversation-id")
    parser.add_argument("--conversation-title")
    parser.add_argument("--contains")
    parser.add_argument("--from-start", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--print-records", action="store_true")
    return parser.parse_args()


def main():
    args = parse_args()
    if args.interval <= 0:
        raise SystemExit("--interval must be positive")
    if args.batch_size < 1 or args.batch_size > 5000:
        raise SystemExit("--batch-size must be between 1 and 5000")
    if args.overlap_seconds < 0:
        raise SystemExit("--overlap-seconds cannot be negative")
    if args.conversation_title and not args.conversation_id:
        # The title filter is resolved from each fresh snapshot below.
        pass

    output = args.output
    if output is None:
        output = RESEARCH_OUTPUT_ROOT / (
            f"ehome2api-live-{datetime.now().strftime('%Y%m%d-%H%M%S')}.ndjson"
        )
    output = output.resolve()
    if not sensitive_output_path_allowed(output):
        raise SystemExit(
            "sensitive live output inside the repository must be under research-output"
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise SystemExit(f"Output already exists: {output}")

    account_root = None
    cursor = 0
    seen_ids = set()
    records = 0
    polls = 0
    failures = 0
    status = "stopped"
    started = datetime.now(LOCAL_TIMEZONE).isoformat()
    print(f"EIM_LIVE_OUTPUT {output}", flush=True)
    try:
        with output.open("x", encoding="utf-8", newline="\n") as stream:
            assert_eim_logged_in()
            account_root = discover_account_root().resolve()
            message_path = account_root / "db" / "msg.db"
            contact_path = account_root / "db" / "contact.db"
            message_state = source_state(message_path)
            contact_state = source_state(contact_path)
            message_db = connect_snapshot(message_path)
            contact_db = connect_snapshot(contact_path)
            try:
                sessions, sessions_by_id, employees, group_names = load_context(
                    contact_db, message_db
                )
                conversation_ids = (
                    {
                        sid
                        for sid, item in sessions_by_id.items()
                        if item.get("title", "") == args.conversation_title
                    }
                    if args.conversation_title
                    else None
                )
                cursor = (
                    0
                    if args.from_start
                    else latest_cursor(message_db, args, conversation_ids)
                )
                if not args.from_start:
                    baseline_query, baseline_parameters = build_query(
                        args, cursor, conversation_ids
                    )
                    seen_ids.update(
                        str(row["msgid_"])
                        for row in message_db.execute(
                            baseline_query, baseline_parameters
                        )
                    )
            finally:
                message_db.close()
                contact_db.close()
            draining = args.from_start

            while True:
                assert_eim_logged_in()
                current_root = discover_account_root()
                if current_root.resolve() != account_root:
                    raise AccountChangedError

                current_message_state = source_state(message_path)
                current_contact_state = source_state(contact_path)
                changed = current_message_state != message_state
                contacts_changed = current_contact_state != contact_state
                if not changed and not contacts_changed and not draining:
                    polls += 1
                    if args.once:
                        status = "once"
                        break
                    time.sleep(args.interval)
                    continue

                message_db = connect_snapshot(message_path)
                contact_db = connect_snapshot(contact_path) if contacts_changed else None
                try:
                    if contact_db is not None:
                        sessions, sessions_by_id, employees, group_names = load_context(
                            contact_db, message_db
                        )
                        conversation_ids = (
                            {
                            sid
                            for sid, item in sessions_by_id.items()
                            if item.get("title", "") == args.conversation_title
                            }
                            if args.conversation_title
                            else None
                        )
                    query, parameters = build_query(args, cursor, conversation_ids)
                    rows = list(message_db.execute(query, parameters))
                    new_in_poll = 0
                    for row in rows:
                        message_id = str(row["msgid_"])
                        if message_id in seen_ids:
                            continue
                        item = normalize(
                            row, sessions, sessions_by_id, employees, group_names
                        )
                        stream.write(compact_json(item) + "\n")
                        stream.flush()
                        if args.print_records:
                            print(compact_json(item), flush=True)
                        seen_ids.add(message_id)
                        records += 1
                        new_in_poll += 1
                    if rows:
                        cursor = max(cursor, max(int(row["msgTime"]) for row in rows))
                        print(
                            "EIM_LIVE_PROGRESS "
                            + compact_json(
                                {
                                    "poll": polls + 1,
                                    "new_records": new_in_poll,
                                    "total_records": records,
                                }
                            ),
                            flush=True,
                        )
                    draining = len(rows) == args.batch_size
                    polls += 1
                    message_state = current_message_state
                    contact_state = current_contact_state
                finally:
                    message_db.close()
                    if contact_db is not None:
                        contact_db.close()
                if args.once:
                    status = "once"
                    break
                if draining:
                    continue
                time.sleep(args.interval)
    except LoggedOutError:
        status = "logged_out"
        print(
            base64.b64decode(LOGOUT_MESSAGE_BASE64).decode("utf-8"), flush=True
        )
        return 2
    except AccountChangedError:
        status = "account_changed"
        print("EIM_LIVE_STOP {\"reason\":\"account_changed\"}", flush=True)
        return 3
    except SnapshotError as error:
        failures += 1
        status = "snapshot_error"
        print(
            "EIM_LIVE_STOP " + compact_json({"reason": type(error).__name__}),
            flush=True,
        )
        return 1
    except KeyboardInterrupt:
        status = "interrupted"
        print("EIM_LIVE_STOP {\"reason\":\"interrupted\"}", flush=True)
        return 0
    finally:
        summary = {
            "status": status,
            "output": str(output),
            "started_at": started,
            "finished_at": datetime.now(LOCAL_TIMEZONE).isoformat(),
            "polls": polls,
            "records": records,
            "snapshot_failures": failures,
        }
        summary_path = Path(str(output) + ".summary.json")
        with summary_path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(compact_json(summary) + "\n")
        print("EIM_LIVE_SUMMARY " + compact_json(summary), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
