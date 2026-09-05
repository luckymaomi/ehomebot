from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config.schema import RuntimeSettings


def parse_runtime(raw: dict[str, Any], *, database_path: Path) -> RuntimeSettings:
    runtime = raw.get("runtime") or {}
    delivery = raw.get("delivery") or {}
    history = raw.get("history") or {}
    messages = raw.get("messages") or {}
    scheduled_prefix = messages.get("scheduled_prefix", "EHOMEBOT 定时任务")
    ai_prefix = messages.get("ai_reply_prefix", "")
    return RuntimeSettings(
        version="0.0.1",
        context_limit=max(256, int(runtime.get("context_limit", 128000))),
        max_reply_chars=max(100, int(delivery.get("max_reply_chars", 500))),
        max_attempts=max(1, int(delivery.get("max_attempts", 3))),
        retry_base_seconds=max(0.0, float(delivery.get("retry_base_seconds", 1.0))),
        database_path=database_path,
        summary_days_default=max(1, int(history.get("summary_days_default", 3))),
        summary_max_messages=max(1, int(history.get("summary_max_messages", 10000))),
        recent_history_messages=max(1, int(history.get("recent_history_messages", 10))),
        short_memory_messages=max(1, int(history.get("short_memory_messages", 2000))),
        scheduled_message_prefix=str(scheduled_prefix if scheduled_prefix is not None else "").strip(),
        ai_reply_prefix=str(ai_prefix if ai_prefix is not None else "").strip(),
    )
