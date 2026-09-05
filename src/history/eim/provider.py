from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path

from core.contracts import ConversationKey, HistoryMessage
from history.eim.models import LOCAL_ZONE
from history.eim.snapshot import connect_snapshot, discover_account_root


def _readable_text(row) -> str:
    content = row["msgContent"]
    try:
        values = json.loads(content)
    except (TypeError, json.JSONDecodeError):
        return str(row["searchText"] or content or "")
    if not isinstance(values, list):
        return str(row["searchText"] or content or "")
    parts = [
        value["content"]
        for value in values
        if isinstance(value, dict) and isinstance(value.get("content"), str)
    ]
    return "".join(parts) or str(row["searchText"] or "")


class EimLocalHistoryProvider:
    """Read normalized recent history from consistent E 家 SQLite/WAL snapshots."""

    def __init__(self, account_root: str | Path | None = None, *, connector=connect_snapshot, root_discoverer=discover_account_root):
        self.account_root = Path(account_root) if account_root else None
        self.connector = connector
        self.root_discoverer = root_discoverer
        self._lock = threading.Lock()

    @property
    def conversations(self):
        return ()

    def load_recent(self, conversation: ConversationKey, limit: int = 30):
        if int(limit) <= 0:
            return ()
        return self._load(conversation, limit=int(limit))

    def load_range(self, conversation: ConversationKey, start: datetime, end: datetime):
        return self._load(conversation, start=start, end=end)

    def _load(self, conversation: ConversationKey, *, limit: int | None = None, start: datetime | None = None, end: datetime | None = None):
        with self._lock:
            root = self.account_root or self.root_discoverer()
            message_db = self.connector(root / "db" / "msg.db")
            contact_db = self.connector(root / "db" / "contact.db")
            user_db = self.connector(root.parent / "userdb" / "user.db")
            try:
                login = user_db.execute("SELECT eid_ FROM t_login_user ORDER BY timestamp DESC LIMIT 1").fetchone()
                if login is None:
                    return ()
                current_user_id = str(login["eid_"])
                employees = {
                    str(row["eid_"]): str(row["name"] or "")
                    for row in contact_db.execute("SELECT eid_, name FROM t_emps")
                }
                group_names = {
                    (str(row["sid_"]), str(row["eid_"])): str(row["nick_name"] or "")
                    for row in contact_db.execute("SELECT sid_, eid_, nick_name FROM t_session_emp")
                }
                parameters: list[object] = [0 if conversation.conversation_type == "personal" else 1, conversation.conversation_id]
                clauses = ["sessionType = ?", "CAST(sid_ AS TEXT) = CAST(? AS TEXT)"]
                if start is not None:
                    clauses.append("msgTime >= ?")
                    parameters.append(int(start.timestamp()))
                if end is not None:
                    clauses.append("msgTime < ?")
                    parameters.append(int(end.timestamp()))
                order = "DESC" if limit is not None else "ASC"
                suffix = " LIMIT ?" if limit is not None else ""
                if limit is not None:
                    parameters.append(limit)
                rows = message_db.execute(
                    "SELECT msgid_, sid_, sessionType, msgType, msgTime, senderID, searchText, msgContent "
                    f"FROM t_msg_records WHERE {' AND '.join(clauses)} "
                    f"ORDER BY msgTime {order}, CAST(msgid_ AS INTEGER) {order}{suffix}",
                    parameters,
                ).fetchall()
                if limit is not None:
                    rows = list(reversed(rows))
                result = []
                for row in rows:
                    sender_id = str(row["senderID"])
                    sender_name = group_names.get((conversation.conversation_id, sender_id), "") or employees.get(sender_id, "")
                    result.append(
                        HistoryMessage(
                            conversation,
                            str(row["msgid_"]),
                            sender_id,
                            sender_name,
                            _readable_text(row),
                            datetime.fromtimestamp(int(row["msgTime"]), LOCAL_ZONE),
                            "assistant" if sender_id == current_user_id else "user",
                            str(row["msgType"]),
                        )
                    )
                return tuple(result)
            finally:
                message_db.close()
                contact_db.close()
                user_db.close()
