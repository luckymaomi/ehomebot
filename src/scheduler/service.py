from __future__ import annotations

import re
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from core.contracts import ConversationKey
from scheduler.models import ScheduledTask, ScheduledTrigger
from scheduler.repository import ScheduleRepository


class Scheduler:
    """Validates schedules and advances durable reminder deadlines."""

    def __init__(self, database_path: str | Path = ":memory:", *, repository=None, clock=None):
        self.repository = repository if repository is not None else ScheduleRepository(database_path)
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def create(
        self,
        conversation: ConversationKey,
        *,
        name: str,
        reminder_text: str,
        schedule_type: str,
        run_at: datetime | None = None,
        interval_minutes: int | None = None,
        daily_time: str = "",
        timezone_name: str = "Asia/Shanghai",
        owner_name: str = "",
        now: datetime | None = None,
    ) -> ScheduledTask:
        current = _aware(now or self.clock())
        title = str(name).strip()
        text = str(reminder_text).strip()
        if not title or len(title) > 120:
            raise ValueError("日程名称必须为 1 到 120 个字符")
        if not text:
            raise ValueError("提醒正文不能为空")
        normalized_type = str(schedule_type).strip().lower()
        next_run = calculate_next_run(
            normalized_type,
            current,
            run_at=run_at,
            interval_minutes=interval_minutes,
            daily_time=daily_time,
            timezone_name=timezone_name,
        )
        task = ScheduledTask(
            "",
            conversation,
            title,
            text,
            normalized_type,
            next_run,
            _aware(run_at).astimezone(timezone.utc) if run_at else None,
            int(interval_minutes) if interval_minutes is not None else None,
            str(daily_time).strip(),
            str(timezone_name).strip() or "Asia/Shanghai",
            owner_name=str(owner_name).strip(),
        )
        return self.repository.create_task(task)

    def list(self, conversation: ConversationKey, *, include_completed: bool = False) -> tuple[ScheduledTask, ...]:
        return self.repository.list_tasks(conversation, enabled_only=not include_completed)

    def delete(self, conversation: ConversationKey, task_id: str) -> bool:
        return self.repository.delete_task(conversation, str(task_id).strip())

    def claim_due(self, now: datetime | None = None) -> tuple[ScheduledTrigger, ...]:
        current = _aware(now or self.clock()).astimezone(timezone.utc)
        claimed = []
        for task in self.repository.list_due(current):
            next_run = self._following_run(task, current)
            trigger = self.repository.claim_due(task, next_run_at=next_run, now=current)
            if trigger:
                claimed.append(trigger)
        return tuple(claimed)

    def pending_triggers(self) -> tuple[ScheduledTrigger, ...]:
        return self.repository.pending_triggers()

    def mark_enqueued(self, trigger_id: str) -> bool:
        return self.repository.mark_enqueued(trigger_id)

    def close(self) -> None:
        self.repository.close()

    @staticmethod
    def _following_run(task: ScheduledTask, now: datetime) -> datetime | None:
        if task.schedule_type == "once":
            return None
        if task.schedule_type == "interval":
            if task.next_run_at is None or task.interval_minutes is None:
                raise ValueError("间隔日程缺少下一次时间或分钟数")
            candidate = task.next_run_at + timedelta(minutes=task.interval_minutes)
            while candidate <= now:
                candidate += timedelta(minutes=task.interval_minutes)
            return candidate
        return calculate_next_run(
            "daily",
            now,
            daily_time=task.daily_time,
            timezone_name=task.timezone,
        )


def calculate_next_run(
    schedule_type: str,
    now: datetime,
    *,
    run_at: datetime | None = None,
    interval_minutes: int | None = None,
    daily_time: str = "",
    timezone_name: str = "Asia/Shanghai",
) -> datetime:
    current = _aware(now).astimezone(timezone.utc)
    if schedule_type not in {"once", "interval", "daily"}:
        raise ValueError("日程类型必须是 once、interval 或 daily")
    if schedule_type == "once":
        if run_at is None:
            raise ValueError("单次日程必须提供 run_at")
        candidate = _aware(run_at).astimezone(timezone.utc)
        if candidate < current - timedelta(minutes=1):
            raise ValueError("单次日程时间不能早于当前时间一分钟以上")
        return candidate
    if schedule_type == "interval":
        minutes = int(interval_minutes or 0)
        if not 1 <= minutes <= 525600:
            raise ValueError("间隔分钟数必须为 1 到 525600")
        return current + timedelta(minutes=minutes)
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(daily_time)):
        raise ValueError("每日时间必须使用 HH:MM 24 小时格式")
    try:
        zone = ZoneInfo(str(timezone_name))
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"无效时区：{timezone_name}") from exc
    hour, minute = map(int, str(daily_time).split(":"))
    local_now = current.astimezone(zone)
    candidate = datetime.combine(local_now.date(), time(hour, minute), zone)
    if candidate <= local_now:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("时间必须包含时区")
    return value
