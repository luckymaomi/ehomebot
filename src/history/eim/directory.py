from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from channels.eim.identity import EimIdentity

from .models import ConversationRef
from .snapshot import connect_snapshot, discover_account_root


class ConversationDirectory:
    def __init__(self, account_root: Path | None = None):
        self.account_root = account_root

    def load_context(self):
        root = self.account_root or discover_account_root()
        message_db = connect_snapshot(root / "db" / "msg.db")
        contact_db = connect_snapshot(root / "db" / "contact.db")
        user_db = connect_snapshot(root.parent / "userdb" / "user.db")
        try:
            login = user_db.execute("SELECT eid_, name FROM t_login_user ORDER BY timestamp DESC LIMIT 1").fetchone()
            if login is None:
                raise RuntimeError("当前登录用户不存在")
            current_user_id = int(login["eid_"])
            employees = {str(row["eid_"]): str(row["name"] or "") for row in contact_db.execute("SELECT eid_, name FROM t_emps")}
            member_names: dict[str, dict[str, str]] = defaultdict(dict)
            for row in contact_db.execute("SELECT sid_, eid_, nick_name FROM t_session_emp"):
                member_names[str(row["sid_"])][str(row["eid_"])] = str(row["nick_name"] or "")
            role_types = {}
            for row in message_db.execute("SELECT sid_, uid_, roleType FROM t_msg_records ORDER BY msgTime DESC"):
                role_types.setdefault((str(row["sid_"]), str(row["uid_"])), int(row["roleType"] or 0))
            refs: dict[tuple[str, str], ConversationRef] = {}
            for row in contact_db.execute("SELECT sid_, uid_, type, title FROM t_session WHERE type IN (0, 1) ORDER BY utime DESC"):
                sid = str(row["sid_"])
                kind = "group" if int(row["type"]) == 1 else "personal"
                title = str(row["title"] or "") or employees.get(sid, "")
                title = title or ("未知个人" if kind == "personal" else "未命名群聊")
                role_id = int(row["uid_"] or 0)
                role_type = role_types.get((sid, str(role_id)), 0 if role_id == current_user_id else 1)
                refs.setdefault((kind, sid), ConversationRef(kind, sid, title, employees.get(sid, sid), role_id, role_type))
            ordered = sorted(refs.values(), key=lambda ref: (ref.conversation_type, ref.conversation_title, ref.conversation_id))
            identity = EimIdentity(root.name, str(current_user_id), str(login["name"] or ""))
            return identity, ordered, employees, {key: dict(value) for key, value in member_names.items()}
        finally:
            message_db.close()
            contact_db.close()
            user_db.close()

    def load(self) -> tuple[EimIdentity, list[ConversationRef]]:
        identity, refs, _employees, _members = self.load_context()
        return identity, refs

    def identity(self) -> EimIdentity:
        root = self.account_root or discover_account_root()
        user_db = connect_snapshot(root.parent / "userdb" / "user.db")
        try:
            login = user_db.execute("SELECT eid_, name FROM t_login_user ORDER BY timestamp DESC LIMIT 1").fetchone()
            if login is None:
                raise RuntimeError("当前登录用户不存在")
            return EimIdentity(root.name, str(login["eid_"]), str(login["name"] or ""))
        finally:
            user_db.close()

    def select_many(self, targets: list[ConversationRef] | tuple[ConversationRef, ...]):
        identity, refs = self.load()
        wanted = {target.key for target in targets}
        selected = [ref for ref in refs if ref.key in wanted]
        if len(selected) != len(wanted):
            raise LookupError("conversation_not_found")
        return identity, selected
