from __future__ import annotations

from datetime import datetime
from threading import Event
from typing import Callable, TextIO

from .directory import ConversationDirectory
from .errors import HistoryError
from .models import ConversationRef, HistoryQuery, MessageRecord, ProgressEvent, LOCAL_ZONE
from .output import write_record
from .protocol import CloudClient, decode_message_text


class CloudHistory:
    def __init__(self, directory: ConversationDirectory | None = None, client_factory=None):
        self.directory = directory or ConversationDirectory()
        self.client_factory = client_factory or (lambda auth: CloudClient(auth))

    def export(self, query: HistoryQuery, stream: TextIO, emit: Callable[[ProgressEvent], None], stop: Event,
               authentication: dict, seen_message_ids: set[str] | None = None) -> dict:
        username, current_user_id, refs = self.directory.select_many(query.targets)
        try:
            _username, _user_id, _all_refs, employees, member_names = self.directory.load_context()
        except AttributeError:
            employees, member_names = {}, {}
        if str(authentication.get("username", "")) != username:
            raise HistoryError("account_changed", "捕获认证与当前账号不一致，请重新健康检查")
        client = self.client_factory(authentication)
        emitted_ids = seen_message_ids if seen_message_ids is not None else set()
        total = pages = missing = 0
        all_reached_end = True
        for position, session in enumerate(refs, 1):
            if stop.is_set():
                return {"status": "stopped", "messages": total, "pages": pages, "processed_sessions": position - 1,
                        "missing_details": missing}
            cursor = 0
            boundary_ids: set[str] = set()
            session_seen: set[str] = set()
            end = False
            emit(ProgressEvent("running", "正在拉取云端历史", len(refs), position - 1, session, pages, total, missing))
            while not end:
                if stop.is_set():
                    return {"status": "stopped", "messages": total, "pages": pages, "processed_sessions": position - 1,
                            "missing_details": missing}
                is_group = session.conversation_type == "group"
                other = int(session.conversation_id) if session.conversation_id.isdigit() and not is_group else 0
                payload = {"groupId": session.conversation_id if is_group else "0", "roleId": session.role_id,
                           "roleType": session.role_type, "sessionTime": cursor, "sessionType": 1 if is_group else 0,
                           "size": 50 + len(boundary_ids), "userId": current_user_id,
                           "userIdMax": max(current_user_id, other) if not is_group else 0,
                           "userIdMin": min(current_user_id, other) if not is_group else 0}
                page = client.post("queryMsgSession", payload, stop)
                indexes = page.get("msgDetails") or []
                unique = []
                for item in indexes:
                    message_id = str(item.get("msgId", ""))
                    if message_id and message_id not in session_seen and message_id not in emitted_ids \
                            and all(str(existing.get("msgId")) != message_id for existing in unique):
                        unique.append(item)
                for offset in range(0, len(unique), 20):
                    batch = unique[offset:offset + 20]
                    details = client.post("queryRoamingDetail", {"dwDstUserId": current_user_id,
                        "msgParams": [{"msgId": str(item["msgId"]), "msgTime": int(item["msgTime"])} for item in batch],
                        "receiverRoleId": session.role_id, "receiverRoleType": session.role_type}, stop)
                    if not isinstance(details, list):
                        raise HistoryError("response_contract_changed", "云端详情响应不是数组")
                    returned = {str(item.get("dwMsgId")): item for item in details}
                    expected = {str(item["msgId"]) for item in batch}
                    missing += len(expected - returned.keys())
                    for message_id, detail in returned.items():
                        session_seen.add(message_id)
                        timestamp = int(detail.get("dwSendTime", 0))
                        if message_id not in expected or message_id in emitted_ids or not query.date_range.contains(timestamp):
                            continue
                        sender_id = str(detail.get("dwSrcUserId", ""))
                        sender_name = member_names.get(session.conversation_id, {}).get(sender_id, "") if is_group else ""
                        sender_name = sender_name or employees.get(sender_id, "")
                        write_record(stream, MessageRecord(session.conversation_type, session.conversation_id,
                            session.conversation_title, sender_id, sender_name,
                            datetime.fromtimestamp(timestamp, LOCAL_ZONE).isoformat(), message_id,
                            detail.get("cmsgType", ""), decode_message_text(detail)))
                        emitted_ids.add(message_id)
                        total += 1
                session_seen.update(str(item.get("msgId", "")) for item in indexes if item.get("msgId") is not None)
                pages += 1
                end = bool(page.get("end"))
                stream.flush()
                emit(ProgressEvent("running", "云端分页完成", len(refs), position - 1, session, pages, total, missing))
                if end or not indexes:
                    break
                next_cursor = min(int(item["msgTime"]) for item in indexes)
                current_boundary = {str(item["msgId"]) for item in indexes if int(item["msgTime"]) == next_cursor}
                if cursor and next_cursor > cursor:
                    raise HistoryError("response_contract_changed", "云端分页游标向前移动")
                if next_cursor < cursor or cursor == 0:
                    cursor, boundary_ids = next_cursor, current_boundary
                else:
                    before = len(boundary_ids)
                    boundary_ids.update(current_boundary)
                    if len(boundary_ids) == before:
                        raise HistoryError("response_contract_changed", "云端分页在边界停滞")
            emit(ProgressEvent("running", "会话完成", len(refs), position, session, pages, total, missing))
            all_reached_end = all_reached_end and end
        return {"status": "completed" if missing == 0 and all_reached_end else "partial", "messages": total, "pages": pages,
                "processed_sessions": len(refs), "failed_sessions": 0, "missing_details": missing}
