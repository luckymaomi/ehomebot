from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from ai.tools.registry import ToolContext, ToolDefinition


class HistoryQueryTool:
    """Exposes bounded conversation history to the model as a read-only capability."""

    def __init__(self, provider, *, max_messages: int = 1000, max_chars: int = 120000):
        self.provider = provider
        self.max_messages = max(1, int(max_messages))
        self.max_chars = max(1000, int(max_chars))

    @property
    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="history_query",
            description="查询当前会话在指定时间范围内的历史消息，可按发送人筛选。需要历史事实时使用此工具。",
            parameters={
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "minimum": 1, "maximum": 180, "description": "向前查询的天数，默认 3。"},
                    "all_history": {"type": "boolean", "description": "设为 true 时查询全部可用历史。"},
                    "sender_id": {"type": "string", "description": "发送人 ID，可选。"},
                    "sender_name": {"type": "string", "description": "发送人姓名，可选。"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "description": "最多返回消息数量。"},
                },
                "additionalProperties": False,
            },
            execute=self.execute,
        )

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> str:
        requested_days = arguments.get("days", context.defaults.get("days", 3))
        all_history = bool(arguments.get("all_history", context.defaults.get("all_history", False)))
        if requested_days is None or str(requested_days).lower() in {"all", "全部", "所有"}:
            all_history = True
        days = None if all_history else int(requested_days)
        if days is not None and not 1 <= days <= 180:
            raise ValueError("days must be between 1 and 180")
        limit = min(self.max_messages, max(1, int(arguments.get("limit", self.max_messages))))
        sender_id = str(arguments.get("sender_id", context.defaults.get("sender_id", "")) or "")
        sender_name = str(arguments.get("sender_name", context.defaults.get("sender_name", "")) or "")
        exclude_message_id = str(context.defaults.get("exclude_message_id", "") or "")
        end = datetime.now(timezone.utc)
        start = datetime.min.replace(tzinfo=timezone.utc) if days is None else end - timedelta(days=days)
        values = self.provider.load_range(context.conversation, start, end)
        selected = [
            item for item in sorted(values, key=lambda value: value.sent_at)
            if item.message_id != exclude_message_id
            and (not sender_id or item.sender_id == sender_id)
            and (not sender_name or item.sender_name == sender_name)
        ][-limit:]
        rows = []
        used = 0
        truncated = False
        for item in selected:
            row = {
                "message_id": item.message_id,
                "sender_id": item.sender_id,
                "sender_name": item.sender_name,
                "sent_at": item.sent_at.isoformat(),
                "message_type": item.message_type,
                "text": item.text,
            }
            encoded = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            if used + len(encoded) + 1 > self.max_chars:
                truncated = True
                break
            rows.append(row)
            used += len(encoded) + 1
        return json.dumps({
            "conversation": context.conversation.value,
            "start": None if days is None else start.isoformat(),
            "end": end.isoformat(),
            "count": len(rows),
            "truncated": truncated or len(rows) < len(selected),
            "messages": rows,
        }, ensure_ascii=False, separators=(",", ":"))
