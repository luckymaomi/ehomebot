"""Create external session/contact context for the cloud-history exporter."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))

from eim_sqlite_snapshot import connect_snapshot, discover_account_root


REPOSITORY_ROOT = Path(__file__).resolve().parents[5]
RESEARCH_OUTPUT_ROOT = (REPOSITORY_ROOT / "research-output").resolve()


def sensitive_output_path_allowed(path):
    if path == REPOSITORY_ROOT:
        return False
    if REPOSITORY_ROOT not in path.parents:
        return True
    return path == RESEARCH_OUTPUT_ROOT or RESEARCH_OUTPUT_ROOT in path.parents


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    return parser.parse_args()


def build_context():
    account_root = discover_account_root()
    message_db = connect_snapshot(account_root / "db" / "msg.db")
    contact_db = connect_snapshot(account_root / "db" / "contact.db")
    user_db = connect_snapshot(account_root.parent / "userdb" / "user.db")
    try:
        login = user_db.execute(
            "SELECT eid_, name FROM t_login_user ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
        if login is None:
            raise RuntimeError("current login user was not found")
        current_user_id = int(login["eid_"])

        employees = {
            str(row["eid_"]): row["name"] or ""
            for row in contact_db.execute("SELECT eid_, name FROM t_emps")
        }
        group_names = {}
        for row in contact_db.execute("SELECT sid_, eid_, nick_name FROM t_session_emp"):
            group_names.setdefault(str(row["sid_"]), {})[str(row["eid_"])] = (
                row["nick_name"] or ""
            )

        role_types = {}
        for row in message_db.execute(
            "SELECT sid_, uid_, roleType FROM t_msg_records ORDER BY msgTime DESC"
        ):
            role_types.setdefault((str(row["sid_"]), str(row["uid_"])), row["roleType"])

        sessions = []
        seen = set()
        for row in contact_db.execute(
            "SELECT sid_, uid_, type, title FROM t_session WHERE type IN (0, 1) "
            "ORDER BY utime DESC"
        ):
            sid = str(row["sid_"])
            role_id = str(row["uid_"])
            key = (sid, role_id, row["type"])
            if key in seen:
                continue
            seen.add(key)
            title = row["title"] or ""
            if not title and row["type"] == 0:
                title = employees.get(sid, "")
            role_type = role_types.get((sid, role_id))
            if role_type is None:
                role_type = 0 if int(role_id) == current_user_id else 1
            sessions.append(
                {
                    "sid": sid,
                    "role_id": int(role_id),
                    "role_type": int(role_type),
                    "session_type": int(row["type"]),
                    "title": title,
                }
            )
        return {
            "account_username": account_root.name,
            "current_user_id": current_user_id,
            "employees": employees,
            "group_names": group_names,
            "sessions": sessions,
        }
    finally:
        message_db.close()
        contact_db.close()
        user_db.close()


def main():
    output = parse_args().output.resolve()
    if not sensitive_output_path_allowed(output):
        raise SystemExit(
            "sensitive context output inside the repository must be under research-output"
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(build_context(), stream, ensure_ascii=False, separators=(",", ":"))
        stream.write("\n")


if __name__ == "__main__":
    main()
