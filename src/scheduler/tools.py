from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from ai.tools.registry import ToolContext, ToolDefinition


class ScheduleToolset:
    """Maps model tool calls to conversation-scoped schedule operations."""

    def __init__(self, scheduler, *, timezone_name: str = "Asia/Shanghai"):
        self.scheduler = scheduler
        self.timezone_name = timezone_name

    @property
    def definitions(self) -> tuple[ToolDefinition, ...]:
        return (self.create_definition, self.list_definition, self.delete_definition)

    @property
    def create_definition(self) -> ToolDefinition:
        return ToolDefinition(
            "schedule_create",
            "在当前会话创建持久提醒。把自然语言时间转换为明确的单次、间隔或每日计划后调用。",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "简短日程名称。"},
                    "reminder_text": {"type": "string", "description": "到期时原样发送到当前会话的提醒正文。"},
                    "schedule_type": {"type": "string", "enum": ["once", "interval", "daily"]},
                    "run_at": {"type": "string", "description": "单次提醒的 ISO-8601 时间，必须带时区。"},
                    "interval_minutes": {"type": "integer", "minimum": 1, "maximum": 525600},
                    "daily_time": {"type": "string", "description": "每日提醒的 24 小时 HH:MM。"},
                    "timezone": {"type": "string", "description": "IANA 时区，默认 Asia/Shanghai。"},
                },
                "required": ["name", "reminder_text", "schedule_type"],
                "additionalProperties": False,
            },
            self._create,
        )

    @property
    def list_definition(self) -> ToolDefinition:
        return ToolDefinition(
            "schedule_list",
            "列出当前会话仍有效的持久提醒。",
            {"type": "object", "properties": {}, "additionalProperties": False},
            self._list,
        )

    @property
    def delete_definition(self) -> ToolDefinition:
        return ToolDefinition(
            "schedule_delete",
            "按任务 ID 删除当前会话的持久提醒。",
            {
                "type": "object",
                "properties": {"task_id": {"type": "string"}},
                "required": ["task_id"],
                "additionalProperties": False,
            },
            self._delete,
        )

    def _create(self, arguments: dict[str, object], context: ToolContext) -> str:
        timezone_name = str(arguments.get("timezone") or self.timezone_name)
        task = self.scheduler.create(
            context.conversation,
            name=str(arguments.get("name") or ""),
            reminder_text=str(arguments.get("reminder_text") or ""),
            schedule_type=str(arguments.get("schedule_type") or ""),
            run_at=_datetime(arguments.get("run_at"), timezone_name),
            interval_minutes=arguments.get("interval_minutes"),
            daily_time=str(arguments.get("daily_time") or ""),
            timezone_name=timezone_name,
            owner_name=str(context.defaults.get("owner_name") or ""),
        )
        return json.dumps(_task_payload(task), ensure_ascii=False, separators=(",", ":"))

    def _list(self, _arguments: dict[str, object], context: ToolContext) -> str:
        tasks = self.scheduler.list(context.conversation)
        return json.dumps(
            {"ok": True, "count": len(tasks), "tasks": [_task_payload(task) for task in tasks]},
            ensure_ascii=False,
            separators=(",", ":"),
        )

    def _delete(self, arguments: dict[str, object], context: ToolContext) -> str:
        task_id = str(arguments.get("task_id") or "").strip()
        if not task_id:
            raise ValueError("task_id 不能为空")
        if not self.scheduler.delete(context.conversation, task_id):
            raise ValueError("当前会话中没有这个日程")
        return json.dumps({"ok": True, "task_id": task_id, "deleted": True}, ensure_ascii=False, separators=(",", ":"))


def _datetime(value: object, timezone_name: str) -> datetime | None:
    if value in {None, ""}:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
    return parsed


def _task_payload(task) -> dict[str, object]:
    return {
        "ok": True,
        "task_id": task.task_id,
        "name": task.name,
        "reminder_text": task.reminder_text,
        "owner_name": task.owner_name,
        "schedule_type": task.schedule_type,
        "next_run_at": task.next_run_at.isoformat() if task.next_run_at else None,
        "timezone": task.timezone,
    }
