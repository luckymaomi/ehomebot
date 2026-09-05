from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from core.contracts import ConversationKey


@dataclass(frozen=True, slots=True)
class HistoryFilter:
    conversation: ConversationKey | None = None
    sender_id: str = ""
    sender_name: str = ""
    start: datetime | None = None
    end: datetime | None = None


class HistoryFeature:
    def __init__(self, provider, summary_service=None):
        self.provider, self.summary_service = provider, summary_service

    def query(self, criteria: HistoryFilter, *, limit=1000):
        start = criteria.start or datetime.min.replace(tzinfo=timezone.utc)
        end = criteria.end or datetime.max.replace(tzinfo=timezone.utc)
        values = self.provider.load_range(criteria.conversation, start, end) if criteria.conversation else [item for conversation in getattr(self.provider, "conversations", ()) for item in self.provider.load_range(conversation, start, end)]
        selected = [item for item in sorted(values, key=lambda value: value.sent_at) if (not criteria.sender_id or item.sender_id == criteria.sender_id) and (not criteria.sender_name or item.sender_name == criteria.sender_name)]
        return tuple(selected[-max(1, limit):])

    def summarize(self, criteria: HistoryFilter, *, days=3):
        if criteria.conversation is None:
            raise ValueError("总结需要指定会话")
        end = criteria.end or datetime.now(timezone.utc)
        default_start = datetime.min.replace(tzinfo=timezone.utc) if days is None else end - timedelta(days=days)
        scoped = HistoryFilter(criteria.conversation, criteria.sender_id, criteria.sender_name, criteria.start or default_start, end)
        values = self.query(scoped, limit=100000)
        if self.summary_service is None:
            raise RuntimeError("消息总结服务未连接")
        argument = "全部" if days is None else f"{days}天"
        return self.summary_service.summarize(criteria.conversation, argument, messages=values)

    def export(self, criteria: HistoryFilter, output, *, limit=100000):
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        values = self.query(criteria, limit=limit)
        with path.open("w", encoding="utf-8", newline="\n") as stream:
            for item in values:
                stream.write(json.dumps({"conversation_type": item.conversation.conversation_type, "conversation_id": item.conversation.conversation_id, "message_id": item.message_id, "sender_id": item.sender_id, "sender_name": item.sender_name, "sent_at": item.sent_at.isoformat(), "message_type": item.message_type, "text": item.text}, ensure_ascii=False, separators=(",", ":")) + "\n")
        return len(values)
