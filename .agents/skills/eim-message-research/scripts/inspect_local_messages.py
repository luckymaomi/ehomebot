"""Inspect eIM messages through transaction-consistent in-memory SQLite snapshots."""

import argparse
import json
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from eim_sqlite_snapshot import connect_snapshot, discover_account_root


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


RELEVANT_TABLES = ("t_msg_records", "t_session", "t_session_emp", "t_emps", "t_login_user")
LOCAL_TIMEZONE = ZoneInfo("Asia/Shanghai")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", action="store_true", help="Print relevant table columns")
    parser.add_argument("--conversation-id", help="Restrict messages to sid_")
    parser.add_argument("--conversation-title", help="Restrict messages to an exact session title")
    parser.add_argument("--contains", help="Restrict messages by searchText substring")
    parser.add_argument("--limit", type=int, default=100, help="Maximum message rows")
    parser.add_argument("--raw", action="store_true", help="Include source-only diagnostic fields")
    return parser.parse_args()


def print_schema(connection, database_name):
    available = {
        row["name"]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    for table in RELEVANT_TABLES:
        if table not in available:
            continue
        columns = [row["name"] for row in connection.execute(f"PRAGMA table_info({table})")]
        print(json.dumps({"database": database_name, "table": table, "columns": columns}, ensure_ascii=False))


def readable_text(row):
    content = row["msgContent"]
    try:
        values = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        return row["searchText"] or content or ""
    if not isinstance(values, list):
        return row["searchText"] or content or ""

    parts = []
    for value in values:
        if not isinstance(value, dict):
            continue
        item = value.get("content")
        if isinstance(item, str):
            parts.append(item)
    return "".join(parts) or row["searchText"] or ""


def query_messages(connection, conversation_ids, contains, limit):
    clauses = []
    parameters = []
    if conversation_ids:
        placeholders = ",".join("?" for _item in conversation_ids)
        clauses.append(f"CAST(sid_ AS TEXT) IN ({placeholders})")
        parameters.extend(conversation_ids)
    if contains:
        clauses.append("searchText LIKE ?")
        parameters.append(f"%{contains}%")
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    parameters.append(limit)
    sql = f"""
        SELECT msgid_, uid_, sid_, sessionType, roleType, msgType, msgTime,
               senderID, senderRoleType, senderRoleID, msgSendType,
               searchText, msgContent
          FROM t_msg_records
          {where}
         ORDER BY msgTime DESC, CAST(msgid_ AS INTEGER) DESC
         LIMIT ?
    """
    return connection.execute(sql, parameters)


def load_contacts(connection):
    sessions = {}
    sessions_by_id = {}
    for row in connection.execute("SELECT sid_, uid_, type, title FROM t_session"):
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


def resolve_conversation_ids(connection, conversation_id, conversation_title):
    if conversation_id:
        return [conversation_id]
    if not conversation_title:
        return []
    return [
        str(row["sid_"])
        for row in connection.execute("SELECT DISTINCT sid_ FROM t_session WHERE title = ?", (conversation_title,))
    ]


def main():
    args = parse_args()
    if args.limit < 1:
        raise SystemExit("--limit must be positive")

    account_root = discover_account_root()
    message_db = connect_snapshot(account_root / "db" / "msg.db")
    contact_db = connect_snapshot(account_root / "db" / "contact.db")
    user_database_path = account_root.parent / "userdb" / "user.db"
    user_db = connect_snapshot(user_database_path) if user_database_path.is_file() else None
    try:
        if args.schema:
            print_schema(message_db, "msg.db")
            print_schema(contact_db, "contact.db")
            if user_db is not None:
                print_schema(user_db, "user.db")
            return

        conversation_ids = resolve_conversation_ids(
            contact_db, args.conversation_id, args.conversation_title
        )
        if args.conversation_title and not conversation_ids:
            raise SystemExit(f"No session has title: {args.conversation_title}")
        sessions, sessions_by_id, employees, group_names = load_contacts(contact_db)

        for row in query_messages(message_db, conversation_ids, args.contains, args.limit):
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
            item = {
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
            if args.raw:
                item.update(
                    {
                        "_uid": uid,
                        "_role_type": row["roleType"],
                        "_sender_role_type": row["senderRoleType"],
                        "_sender_role_id": str(row["senderRoleID"]),
                        "_send_type": row["msgSendType"],
                    }
                )
            print(json.dumps(item, ensure_ascii=False, separators=(",", ":")))
    finally:
        message_db.close()
        contact_db.close()
        if user_db is not None:
            user_db.close()


if __name__ == "__main__":
    main()
