from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True, slots=True)
class ScheduledJobConfig:
    job_id: str
    conversation_type: str
    conversation_id: str
    text: str
    run_at: datetime
    repeat_seconds: float | None = None
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class SchedulerSettings:
    jobs: tuple[ScheduledJobConfig, ...] = ()


def parse_scheduler(raw: dict[str, Any]) -> SchedulerSettings:
    section = raw.get("scheduler") or {}
    jobs = []
    for index, item in enumerate(section.get("jobs") or []):
        if not isinstance(item, dict):
            raise ValueError(f"scheduler.jobs[{index}] 必须是 JSON 对象")
        job_id = str(item.get("id") or "").strip()
        conversation_type = str(item.get("conversation_type") or "").strip()
        conversation_id = str(item.get("conversation_id") or "").strip()
        text = str(item.get("text") or "").strip()
        if not job_id or conversation_type not in {"personal", "group"} or not conversation_id or not text:
            raise ValueError(f"scheduler.jobs[{index}] 缺少有效的 id、会话或正文")
        run_at = _datetime(item.get("run_at"), index)
        repeat = item.get("repeat_seconds")
        repeat_seconds = None if repeat in {None, ""} else float(repeat)
        if repeat_seconds is not None and repeat_seconds <= 0:
            raise ValueError(f"scheduler.jobs[{index}].repeat_seconds 必须大于 0")
        jobs.append(
            ScheduledJobConfig(
                job_id,
                conversation_type,
                conversation_id,
                text,
                run_at,
                repeat_seconds,
                _bool(item.get("enabled"), True),
            )
        )
    return SchedulerSettings(tuple(jobs))


def _bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"", "0", "false", "no", "off"}


def _datetime(value: Any, index: int) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"scheduler.jobs[{index}].run_at 必须是 ISO-8601 时间") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
