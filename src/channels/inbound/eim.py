from __future__ import annotations

from datetime import datetime, timezone

from core.contracts import ConversationKey, MessageEvent


def message_from_msgnotice(payload: dict[str, object], *, bot_name: str = "") -> MessageEvent:
    session_type = int(payload.get("session_type", payload.get("sessionType", 0)) or 0)
    if session_type not in {0, 1}:
        raise ValueError(f"未知 MSGNOTICE 会话类型：{session_type}")
    conversation_id = str(
        payload.get("session_id")
        or payload.get("conversation_id")
        or payload.get("sender_id")
        or payload.get("senderID")
        or ""
    )
    sender_id = str(payload.get("sender_id") or payload.get("senderID") or "")
    text = str(payload.get("text") or payload.get("message") or payload.get("body") or "")
    mentioned_bot = bool(payload.get("mentioned_bot", payload.get("mentionedBot", False)))
    if not mentioned_bot and bot_name:
        mentioned_bot = f"@{bot_name}" in text or f"＠{bot_name}" in text
    return MessageEvent(
        message_id=str(payload.get("message_id") or payload.get("messageID") or payload.get("messageId") or ""),
        conversation=ConversationKey("group" if session_type == 1 else "personal", conversation_id),
        sender_id=sender_id,
        direction="inbound",
        origin="remote",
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
