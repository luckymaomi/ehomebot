from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Callable, Mapping, Sequence

from channels.eim.identity import EimIdentity
from core.contracts import ConversationKey
from history.contracts import HistoryPage, HistoryRecord

from .errors import HistoryError
from .models import ConversationRef, LOCAL_ZONE
from .protocol import CloudClient, decode_message_text


class EimCloudHistoryProvider:
    def __init__(
        self,
        identity: EimIdentity,
        conversations: Sequence[ConversationRef],
        employees: Mapping[str, str],
        member_names: Mapping[str, Mapping[str, str]],
        authentication: Mapping[str, str],
        *,
        client_factory: Callable[[dict[str, str]], CloudClient] | None = None,
    ):
        if str(authentication.get("username") or "") != identity.workspace_id:
            raise HistoryError("account_changed", "历史认证与当前工作区账号不一致")
        self.identity = identity
        self.conversations = {ConversationKey(item.conversation_type, item.conversation_id): item for item in conversations}
        self.employees = {str(key): str(value) for key, value in employees.items()}
        self.member_names = {
            str(conversation_id): {str(key): str(value) for key, value in names.items()}
            for conversation_id, names in member_names.items()
        }
        self.authentication = {str(key): str(value) for key, value in authentication.items()}
        self.client = (client_factory or CloudClient)(dict(self.authentication))

    def query(
        self,
        conversation: ConversationKey,
        *,
        start: datetime | None,
        end: datetime | None,
        limit: int,
        before_time: int = 0,
        boundary_message_ids: tuple[str, ...] = (),
        sender_id: str = "",
        sender_name: str = "",
        stop=None,
    ) -> HistoryPage:
        try:
            session = self.conversations[conversation]
        except KeyError as exc:
            raise ValueError(f"当前目录中没有会话: {conversation.value}") from exc
        if stop is not None and stop.is_set():
            raise InterruptedError("历史查询已取消")
        page_limit = min(100, max(1, int(limit)))
        boundary_ids = {str(value) for value in boundary_message_ids if str(value)}
        is_group = conversation.conversation_type == "group"
        current_user_id = int(self.identity.protocol_user_id)
        other_user_id = int(conversation.conversation_id) if not is_group and conversation.conversation_id.isdigit() else 0
        payload = {
            "groupId": conversation.conversation_id if is_group else "0",
            "roleId": session.role_id,
            "roleType": session.role_type,
            "sessionTime": int(before_time),
            "sessionType": 1 if is_group else 0,
            "size": min(100, page_limit + len(boundary_ids)),
            "userId": current_user_id,
            "userIdMax": max(current_user_id, other_user_id) if not is_group else 0,
            "userIdMin": min(current_user_id, other_user_id) if not is_group else 0,
        }
        page = self.client.post("queryMsgSession", payload, stop)
        if not isinstance(page, dict):
            raise HistoryError("response_contract_changed", "云端索引响应不是对象")
        indexes = page.get("msgDetails") or []
        if not isinstance(indexes, list):
            raise HistoryError("response_contract_changed", "云端索引列表格式无效")
        unique_indexes = []
        seen_indexes = set(boundary_ids)
        for item in indexes:
            if not isinstance(item, dict):
                continue
            message_id = str(item.get("msgId") or "")
            if not message_id or message_id in seen_indexes:
                continue
            seen_indexes.add(message_id)
            unique_indexes.append(item)

        details_by_id = {}
        for offset in range(0, len(unique_indexes), 20):
            batch = unique_indexes[offset:offset + 20]
            details = self.client.post("queryRoamingDetail", {
                "dwDstUserId": current_user_id,
                "msgParams": [
                    {"msgId": str(item["msgId"]), "msgTime": int(item["msgTime"])}
                    for item in batch
                ],
                "receiverRoleId": session.role_id,
                "receiverRoleType": session.role_type,
            }, stop)
            if not isinstance(details, list):
                raise HistoryError("response_contract_changed", "云端详情响应不是数组")
            expected = {str(item["msgId"]) for item in batch}
            for detail in details:
                if not isinstance(detail, dict):
                    continue
                message_id = str(detail.get("dwMsgId") or "")
                if message_id in expected and message_id not in details_by_id:
                    details_by_id[message_id] = detail

        indexes_by_id = {
            str(item.get("msgId") or ""): item
            for item in indexes
            if isinstance(item, dict) and item.get("msgId") and item.get("msgTime") is not None
        }
        recall_source_details = {
            message_id: detail
            for message_id, detail in details_by_id.items()
        }
        recall_source_indexes = {}
        for detail in details_by_id.values():
            try:
                is_recall = int(detail.get("cmsgType")) == 50
            except (TypeError, ValueError):
                is_recall = False
            source_message_id = str(detail.get("dwSrcMsgId") or "")
            if is_recall and source_message_id not in {"", "0"} and source_message_id not in details_by_id:
                source_index = indexes_by_id.get(source_message_id)
                if source_index is not None:
                    recall_source_indexes[source_message_id] = source_index
        for offset in range(0, len(recall_source_indexes), 20):
            batch = list(recall_source_indexes.values())[offset:offset + 20]
            source_details = self.client.post("queryRoamingDetail", {
                "dwDstUserId": current_user_id,
                "msgParams": [
                    {"msgId": str(item["msgId"]), "msgTime": int(item["msgTime"])}
                    for item in batch
                ],
                "receiverRoleId": session.role_id,
                "receiverRoleType": session.role_type,
            }, stop)
            if not isinstance(source_details, list):
                raise HistoryError("response_contract_changed", "云端撤回源消息详情响应不是数组")
            expected = {str(item["msgId"]) for item in batch}
            for detail in source_details:
                if not isinstance(detail, dict):
                    continue
                message_id = str(detail.get("dwMsgId") or "")
                if message_id in expected and message_id not in recall_source_details:
                    recall_source_details[message_id] = detail

        records = []
        for item in unique_indexes:
            message_id = str(item["msgId"])
            detail = details_by_id.get(message_id)
            if detail is None:
                continue
            sent_at = datetime.fromtimestamp(int(detail.get("dwSendTime") or 0), LOCAL_ZONE)
            if start is not None and sent_at < _aware(start):
                continue
            if end is not None and sent_at >= _aware(end):
                continue
            resolved_sender_id = str(detail.get("dwSrcUserId") or "")
            resolved_sender_name = self._sender_name(
                conversation.conversation_id,
                resolved_sender_id,
                is_group=is_group,
            )
            if sender_id and resolved_sender_id != sender_id:
                continue
            if sender_name and resolved_sender_name != sender_name:
                continue
            source_detail = recall_source_details.get(str(detail.get("dwSrcMsgId") or ""))
            decoded_text = decode_message_text(detail, source_detail)
            if source_detail is not None and str(detail.get("cmsgType") or "") == "50":
                source_sender_id = str(source_detail.get("dwSrcUserId") or "")
                source_sender_name = self._sender_name(
                    conversation.conversation_id,
                    source_sender_id,
                    is_group=is_group,
                )
                decoded_text = _with_source_sender_name(decoded_text, source_sender_name)
            records.append(HistoryRecord(
                conversation.conversation_type,
                conversation.conversation_id,
                session.conversation_title,
                resolved_sender_id,
                resolved_sender_name,
                sent_at,
                message_id,
                detail.get("cmsgType", ""),
                decoded_text,
            ))
        records.sort(key=lambda item: (item.sent_at, item.message_id))

        server_end = _parse_end(page.get("end"))
        index_times = [
            int(item["msgTime"])
            for item in indexes
            if isinstance(item, dict) and item.get("msgTime") is not None
        ]
        reached_end = server_end or not indexes
        next_args = {}
        if indexes:
            try:
                next_time = min(int(item["msgTime"]) for item in indexes if isinstance(item, dict))
            except (KeyError, TypeError, ValueError) as exc:
                raise HistoryError("response_contract_changed", "云端索引缺少消息时间") from exc
            next_boundary = {
                str(item.get("msgId") or "")
                for item in indexes
                if isinstance(item, dict) and int(item.get("msgTime") or 0) == next_time
            }
            if before_time and next_time > before_time:
                raise HistoryError("response_contract_changed", "云端分页时间向前移动")
            if before_time and next_time == before_time:
                next_boundary.update(boundary_ids)
                if next_boundary == boundary_ids:
                    raise HistoryError("response_contract_changed", "云端分页在边界停滞")
            if start is not None and next_time < int(_aware(start).timestamp()):
                reached_end = True
            if not reached_end:
                next_args = {
                    "before_time": next_time,
                    "boundary_message_ids": sorted(value for value in next_boundary if value),
                }
        return HistoryPage(
            tuple(records),
            not reached_end,
            next_args,
            missing_details=len(unique_indexes) - len(details_by_id),
            server_end=server_end,
            index_count=len(indexes),
            min_message_time=min(index_times) if index_times else None,
            max_message_time=max(index_times) if index_times else None,
        )

    def _sender_name(self, conversation_id: str, sender_id: str, *, is_group: bool) -> str:
        group_name = self.member_names.get(conversation_id, {}).get(sender_id, "") if is_group else ""
        if group_name:
            return group_name
        employee_name = self.employees.get(sender_id, "")
        if employee_name:
            return employee_name
        return self.identity.display_name if sender_id == self.identity.protocol_user_id else ""


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _with_source_sender_name(text: str, sender_name: str) -> str:
    if not text or not sender_name:
        return text
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return text
    if not isinstance(value, dict) or value.get("type") != "recall":
        return text
    ordered = {}
    inserted = False
    for key, item in value.items():
        ordered[key] = item
        if key == "source_sender_id":
            ordered["source_sender_name"] = sender_name
            inserted = True
    if not inserted:
        ordered["source_sender_name"] = sender_name
    return json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))


def _parse_end(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "end"}
    return False
