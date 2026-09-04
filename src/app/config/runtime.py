from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config.schema import RuntimeSettings


def parse_runtime(raw: dict[str, Any]) -> RuntimeSettings:
    return RuntimeSettings(
        version=str(raw.get("version", "0.1.0")),
        bot_id=str(raw.get("bot_id", "")),
        bot_name=str(raw.get("bot_name", "EhomeBot")),
        context_limit=max(256, int(raw.get("context_limit", 128000))),
        max_reply_chars=max(100, int(raw.get("max_reply_chars", 500))),
        max_attempts=max(1, int(raw.get("max_attempts", 3))),
        retry_base_seconds=max(0.0, float(raw.get("retry_base_seconds", 1.0))),
        database_path=Path(raw.get("database_path", ".ehomebot/runtime.db")),
        summary_days_default=max(1, int(raw.get("summary_days_default", 3))),
        summary_max_messages=max(1, int(raw.get("summary_max_messages", 10000))),
    )
