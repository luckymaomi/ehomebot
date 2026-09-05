from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from core.contracts import ConversationKey


ScheduleType = Literal["once", "interval", "daily"]
TriggerStatus = Literal["pending", "enqueued"]


@dataclass(frozen=True, slots=True)
class ScheduledTask:
    task_id: str
    conversation: ConversationKey
    name: str
    reminder_text: str
    schedule_type: ScheduleType
    next_run_at: datetime | None
    run_at: datetime | None = None
    interval_minutes: int | None = None
    daily_time: str = ""
    timezone: str = "Asia/Shanghai"
    enabled: bool = True
    last_trigger_at: datetime | None = None
    run_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None
    owner_name: str = ""


@dataclass(frozen=True, slots=True)
class ScheduledTrigger:
    trigger_id: str
    task_id: str
    conversation: ConversationKey
    reminder_text: str
    scheduled_for: datetime
    status: TriggerStatus
    delivery_source_id: str
    created_at: datetime
    updated_at: datetime
    owner_name: str = ""
