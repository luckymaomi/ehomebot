"""Export all personal and group history from read-only eIM database snapshots."""

import argparse
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))

from eim_runtime import logged_in_eim
from eim_sqlite_snapshot import connect_snapshot, discover_account_root


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


REPOSITORY_ROOT = Path(__file__).resolve().parents[5]
RESEARCH_OUTPUT_ROOT = (REPOSITORY_ROOT / "research-output").resolve()
LOCAL_TIMEZONE = ZoneInfo("Asia/Shanghai")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--conversation-id", help="Only export this stable conversation ID")
    parser.add_argument("--conversation-title", help="Only export sessions with this exact title")
    return parser.parse_args()


def default_output_path():
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return RESEARCH_OUTPUT_ROOT / f"ehome2api-local-history-{timestamp}.ndjson"


def sensitive_output_path_allowed(path):
    if path == REPOSITORY_ROOT:
        return False
    if REPOSITORY_ROOT not in path.parents:
        return True
    return path == RESEARCH_OUTPUT_ROOT or RESEARCH_OUTPUT_ROOT in path.parents


def readable_text(row):
    content = row["msgContent"]
    try:
        values = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        return row["searchText"] or content or ""
    if not isinstance(values, list):
        return row["searchText"] or content or ""
    parts = [
        value["content"]
        for value in values
        if isinstance(value, dict) and isinstance(value.get("content"), str)
    ]
    return "".join(parts) or row["searchText"] or ""


def load_contacts(connection):
    sessions = {}
    sessions_by_id = {}
    for row in connection.execute(
        "SELECT sid_, uid_, type, title FROM t_session WHERE type IN (0, 1)"
    ):
        item = {"type": row["type"], "title": row["title"] or ""}
        sessions[(str(row["sid_"]), str(row["uid_"]))] = item
        sessions_by_id.setdefault(str(row["sid_"]), item)
    employees = {
        str(row["eid_"]): row["name"] or ""
        for row in connection.execute("SELECT eid_, name FROM t_emps")
    }
    group_names = {
        (str(row["sid_"]), str(row["eid_"])): row["nick_name"] or ""
        for row in connection.execute("SELECT sid_, eid_, nick_name FROM t_session_emp")
    }
    return sessions, sessions_by_id, employees, group_names


def selected_conversation_ids(connection, conversation_id, conversation_title):
    if conversation_id:
        return {conversation_id}
    if not conversation_title:
        return None
    identifiers = {
        str(row["sid_"])
        for row in connection.execute(
            "SELECT DISTINCT sid_ FROM t_session WHERE type IN (0, 1) AND title = ?",
            (conversation_title,),
        )
    }
    if not identifiers:
        raise RuntimeError(f"No session has title: {conversation_title}")
    return identifiers


def query_messages(connection, conversation_ids):
    where = "WHERE sessionType IN (0, 1)"
    parameters = []
    if conversation_ids:
        placeholders = ",".join("?" for _item in conversation_ids)
        where += f" AND CAST(sid_ AS TEXT) IN ({placeholders})"
        parameters.extend(sorted(conversation_ids))
    return connection.execute(
        f"""
        SELECT msgid_, uid_, sid_, sessionType, msgType, msgTime,
               senderID, searchText, msgContent
          FROM t_msg_records
          {where}
         ORDER BY msgTime, CAST(msgid_ AS INTEGER)
        """,
        parameters,
    )


def normalize(row, sessions, sessions_by_id, employees, group_names):
    sid = str(row["sid_"])
    uid = str(row["uid_"])
    sender_id = str(row["senderID"])
    session = sessions.get((sid, uid)) or sessions_by_id.get(sid) or {}
    is_group = row["sessionType"] == 1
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
        "sent_at": datetime.fromtimestamp(row["msgTime"], LOCAL_TIMEZONE).isoformat(),
        "message_id": str(row["msgid_"]),
        "message_type": row["msgType"],
        "text": readable_text(row),
    }


def main():
    args = parse_args()
    logged_in_eim()
    output = (args.output or default_output_path()).resolve()
    if not sensitive_output_path_allowed(output):
        raise SystemExit("sensitive output inside the repository must be under research-output")
    if output.exists():
        raise SystemExit(f"output already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    print(f"EIM_LOCAL_HISTORY_OUTPUT {output}", flush=True)

    account_root = discover_account_root()
    message_db = connect_snapshot(account_root / "db" / "msg.db")
    contact_db = connect_snapshot(account_root / "db" / "contact.db")
    counts = Counter()
    conversations = set()
    seen_messages = set()
    try:
        sessions, sessions_by_id, employees, group_names = load_contacts(contact_db)
        conversation_ids = selected_conversation_ids(
            contact_db, args.conversation_id, args.conversation_title
        )
        with output.open("x", encoding="utf-8", newline="\n") as stream:
            for row in query_messages(message_db, conversation_ids):
                message_id = str(row["msgid_"])
                if message_id in seen_messages:
                    continue
                seen_messages.add(message_id)
                record = normalize(row, sessions, sessions_by_id, employees, group_names)
                stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
                counts[record["conversation_type"]] += 1
                conversations.add((record["conversation_type"], record["conversation_id"]))
            stream.flush()
    finally:
        message_db.close()
        contact_db.close()

    logged_in_eim()
    result = {
        "status": "completed",
        "output": str(output),
        "messages": sum(counts.values()),
        "conversations": len(conversations),
        "conversation_types": {"personal": counts["personal"], "group": counts["group"]},
    }
    print("EIM_LOCAL_HISTORY_EXPORT " + json.dumps(result, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
