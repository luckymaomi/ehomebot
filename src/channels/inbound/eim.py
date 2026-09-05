from __future__ import annotations

from datetime import datetime, timezone

from core.contracts import ConversationKey, MessageEvent

MOBILE_SYNC_SESSION_TYPES = frozenset({3, 4})


def mobile_sync_belongs_to_account(payload: dict[str, object], current_account_id: object) -> bool:
    account_id = str(current_account_id or "").strip()
    if not account_id:
        return False
    return all(
        str(payload.get(field) or "").strip() == account_id
        for field in ("sender_id", "receiver_id", "sender_role_id")
    )


def message_from_msgnotice(
    payload: dict[str, object],
    *,
    bot_name: str = "",
    current_account_id: object = "",
) -> MessageEvent:
    session_type = int(payload.get("session_type", payload.get("sessionType", 0)) or 0)
    if session_type not in {0, 1, *MOBILE_SYNC_SESSION_TYPES}:
        raise ValueError(f"未知 MSGNOTICE 会话类型：{session_type}")
    sender_id = str(payload.get("sender_id") or payload.get("senderID") or "")
    if session_type in MOBILE_SYNC_SESSION_TYPES and not mobile_sync_belongs_to_account(
        payload,
        current_account_id,
    ):
        raise ValueError("手机同步 MSGNOTICE 未通过当前账号字段核验")
    if session_type == 0:
        conversation_id = sender_id
    else:
        conversation_id = str(payload.get("session_id") or payload.get("conversation_id") or "")
    text = str(payload.get("text") or payload.get("message") or payload.get("body") or "")
    mentioned_bot = bool(payload.get("mentioned_bot", payload.get("mentionedBot", False)))
    if not mentioned_bot and bot_name:
        mentioned_bot = f"@{bot_name}" in text or f"＠{bot_name}" in text
    mobile_sync = session_type in MOBILE_SYNC_SESSION_TYPES
    return MessageEvent(
        message_id=str(payload.get("message_id") or payload.get("messageID") or payload.get("messageId") or ""),
        conversation=ConversationKey("group" if session_type in {1, 4} else "personal", conversation_id),
        sender_id=sender_id,
        direction="outbound" if mobile_sync else "inbound",
        origin="operator" if mobile_sync else "remote",
        sender_name=str(payload.get("sender_name") or payload.get("senderName") or ""),
        text=text,
        message_type=str(payload.get("message_type") or payload.get("messageType") or "text"),
        sent_at=_timestamp(payload),
        mentioned_bot=mentioned_bot,
        metadata=dict(payload),
    )


def _timestamp(payload: dict[str, object]) -> datetime:
    value = payload.get("sent_at") or payload.get("send_time") or payload.get("sendTime")
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else datetime.now(timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)
