from __future__ import annotations

import os
import sqlite3
import threading
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from core.contracts import ConversationKey
from scheduler.models import ScheduledTask, ScheduledTrigger


class ScheduleRepository:
    """Owns durable scheduled task and trigger facts."""

    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)
        parent = os.path.dirname(self.database_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._guard = threading.RLock()
        self._db = sqlite3.connect(self.database_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS scheduled_tasks(
                task_id TEXT PRIMARY KEY,
                conversation_key TEXT NOT NULL,
                name TEXT NOT NULL,
                reminder_text TEXT NOT NULL,
                schedule_type TEXT NOT NULL,
                run_at TEXT,
                interval_minutes INTEGER,
                daily_time TEXT,
                timezone TEXT NOT NULL,
                next_run_at TEXT,
                enabled INTEGER NOT NULL,
                last_trigger_at TEXT,
                run_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                owner_name TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_scheduled_tasks_due
            ON scheduled_tasks(enabled,next_run_at);
            CREATE INDEX IF NOT EXISTS idx_scheduled_tasks_conversation
            ON scheduled_tasks(conversation_key,enabled,next_run_at);
            CREATE TABLE IF NOT EXISTS scheduled_triggers(
                trigger_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                conversation_key TEXT NOT NULL,
                reminder_text TEXT NOT NULL,
                scheduled_for TEXT NOT NULL,
                status TEXT NOT NULL,
                delivery_source_id TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                owner_name TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(task_id) REFERENCES scheduled_tasks(task_id) ON DELETE CASCADE,
                UNIQUE(task_id,scheduled_for)
            );
            CREATE INDEX IF NOT EXISTS idx_scheduled_triggers_pending
            ON scheduled_triggers(status,scheduled_for);
            """
        )
        self._ensure_column("scheduled_tasks", "owner_name", "TEXT NOT NULL DEFAULT ''")
        self._ensure_column("scheduled_triggers", "owner_name", "TEXT NOT NULL DEFAULT ''")
        self._db.commit()

    def _ensure_column(self, table: str, column: str, definition: str) -> None:
        columns = {str(row[1]) for row in self._db.execute(f"PRAGMA table_info({table})")}
        if column not in columns:
            self._db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def create_task(self, task: ScheduledTask) -> ScheduledTask:
        now = datetime.now(timezone.utc)
        record = replace(
            task,
            task_id=task.task_id or uuid.uuid4().hex,
            created_at=task.created_at or now,
            updated_at=task.updated_at or now,
        )
        with self._guard:
            self._db.execute(
                """
                INSERT INTO scheduled_tasks(
                    task_id,conversation_key,name,reminder_text,schedule_type,run_at,
                    interval_minutes,daily_time,timezone,next_run_at,enabled,last_trigger_at,
                    run_count,created_at,updated_at,owner_name
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                self._task_values(record),
            )
            self._db.commit()
        return record

    def load_task(self, task_id: str) -> ScheduledTask | None:
        with self._guard:
            row = self._db.execute("SELECT * FROM scheduled_tasks WHERE task_id=?", (task_id,)).fetchone()
        return self._task(row) if row else None

    def list_tasks(
        self,
        conversation: ConversationKey | None = None,
        *,
        enabled_only: bool = False,
    ) -> tuple[ScheduledTask, ...]:
        clauses = []
        parameters: list[object] = []
        if conversation is not None:
            clauses.append("conversation_key=?")
            parameters.append(conversation.value)
        if enabled_only:
            clauses.append("enabled=1")
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._guard:
            rows = self._db.execute(
                f"SELECT * FROM scheduled_tasks{where} ORDER BY next_run_at IS NULL,next_run_at,created_at",
                parameters,
            ).fetchall()
        return tuple(self._task(row) for row in rows)

    def list_due(self, now: datetime) -> tuple[ScheduledTask, ...]:
        with self._guard:
            rows = self._db.execute(
                """
                SELECT * FROM scheduled_tasks
                WHERE enabled=1 AND next_run_at IS NOT NULL AND next_run_at<=?
                ORDER BY next_run_at,created_at
                """,
                (_iso(now),),
            ).fetchall()
        return tuple(self._task(row) for row in rows)

    def delete_task(self, conversation: ConversationKey, task_id: str) -> bool:
        with self._guard:
            changed = self._db.execute(
                "DELETE FROM scheduled_tasks WHERE task_id=? AND conversation_key=?",
                (task_id, conversation.value),
            ).rowcount
            self._db.commit()
        return changed == 1

    def claim_due(
        self,
        task: ScheduledTask,
        *,
        next_run_at: datetime | None,
        now: datetime,
    ) -> ScheduledTrigger | None:
        if task.next_run_at is None:
            return None
        scheduled_for = _iso(task.next_run_at)
        trigger_id = uuid.uuid4().hex
        source_id = f"schedule:{trigger_id}"
        now_text = _iso(now)
        with self._guard:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                current = self._db.execute(
                    "SELECT enabled,next_run_at FROM scheduled_tasks WHERE task_id=?",
                    (task.task_id,),
                ).fetchone()
                if current is None or not current["enabled"] or current["next_run_at"] != scheduled_for:
                    self._db.rollback()
                    return None
                inserted = self._db.execute(
                    """
                    INSERT OR IGNORE INTO scheduled_triggers(
                        trigger_id,task_id,conversation_key,reminder_text,scheduled_for,
                        status,delivery_source_id,created_at,updated_at,owner_name
                    ) VALUES(?,?,?,?,?,'pending',?,?,?,?)
                    """,
                    (
                        trigger_id,
                        task.task_id,
                        task.conversation.value,
                        task.reminder_text,
                        scheduled_for,
                        source_id,
                        now_text,
                        now_text,
                        task.owner_name,
                    ),
                ).rowcount
                if inserted != 1:
                    self._db.rollback()
                    return None
                advanced = self._db.execute(
                    """
                    UPDATE scheduled_tasks SET
                        enabled=?,next_run_at=?,last_trigger_at=?,run_count=run_count+1,updated_at=?
                    WHERE task_id=? AND enabled=1 AND next_run_at=?
                    """,
                    (
                        int(next_run_at is not None),
                        _iso(next_run_at) if next_run_at else None,
                        scheduled_for,
                        now_text,
                        task.task_id,
                        scheduled_for,
                    ),
                ).rowcount
                if advanced != 1:
                    raise RuntimeError("日程到期状态更新失败")
                self._db.commit()
            except Exception:
                self._db.rollback()
                raise
        return ScheduledTrigger(
            trigger_id,
            task.task_id,
            task.conversation,
            task.reminder_text,
            task.next_run_at,
            "pending",
            source_id,
            now,
            now,
            task.owner_name,
        )

    def pending_triggers(self) -> tuple[ScheduledTrigger, ...]:
        with self._guard:
            rows = self._db.execute(
                "SELECT * FROM scheduled_triggers WHERE status='pending' ORDER BY scheduled_for,created_at"
            ).fetchall()
        return tuple(self._trigger(row) for row in rows)

    def mark_enqueued(self, trigger_id: str) -> bool:
        with self._guard:
            changed = self._db.execute(
                """
                UPDATE scheduled_triggers SET status='enqueued',updated_at=?
                WHERE trigger_id=? AND status='pending'
                """,
                (_iso(datetime.now(timezone.utc)), trigger_id),
            ).rowcount
            self._db.commit()
        return changed == 1

    def list_triggers(self, task_id: str | None = None) -> tuple[ScheduledTrigger, ...]:
        with self._guard:
            if task_id:
                rows = self._db.execute(
                    "SELECT * FROM scheduled_triggers WHERE task_id=? ORDER BY scheduled_for",
                    (task_id,),
                ).fetchall()
            else:
                rows = self._db.execute("SELECT * FROM scheduled_triggers ORDER BY scheduled_for").fetchall()
        return tuple(self._trigger(row) for row in rows)

    def close(self) -> None:
        with self._guard:
            if self._db is not None:
                self._db.close()
                self._db = None

    @staticmethod
    def _task_values(task: ScheduledTask) -> tuple[object, ...]:
        return (
            task.task_id,
            task.conversation.value,
            task.name,
            task.reminder_text,
            task.schedule_type,
            _iso(task.run_at) if task.run_at else None,
            task.interval_minutes,
            task.daily_time,
            task.timezone,
            _iso(task.next_run_at) if task.next_run_at else None,
            int(task.enabled),
            _iso(task.last_trigger_at) if task.last_trigger_at else None,
            task.run_count,
            _iso(task.created_at),
            _iso(task.updated_at),
            task.owner_name,
        )

    @staticmethod
    def _task(row: sqlite3.Row) -> ScheduledTask:
        return ScheduledTask(
            str(row["task_id"]),
            _conversation(str(row["conversation_key"])),
            str(row["name"]),
            str(row["reminder_text"]),
            str(row["schedule_type"]),
            _datetime(row["next_run_at"]),
            _datetime(row["run_at"]),
            int(row["interval_minutes"]) if row["interval_minutes"] is not None else None,
            str(row["daily_time"] or ""),
            str(row["timezone"]),
            bool(row["enabled"]),
            _datetime(row["last_trigger_at"]),
            int(row["run_count"]),
            _datetime(row["created_at"]),
            _datetime(row["updated_at"]),
            str(row["owner_name"] or ""),
        )

    @staticmethod
    def _trigger(row: sqlite3.Row) -> ScheduledTrigger:
        return ScheduledTrigger(
            str(row["trigger_id"]),
            str(row["task_id"]),
            _conversation(str(row["conversation_key"])),
            str(row["reminder_text"]),
            _datetime(row["scheduled_for"]),
            str(row["status"]),
            str(row["delivery_source_id"]),
            _datetime(row["created_at"]),
            _datetime(row["updated_at"]),
            str(row["owner_name"] or ""),
        )


def _conversation(value: str) -> ConversationKey:
    kind, identifier = value.split(":", 1)
    return ConversationKey(kind, identifier)


def _iso(value: datetime | None) -> str:
    if value is None:
        raise ValueError("datetime must not be empty")
    if value.tzinfo is None:
        raise ValueError("datetime must include timezone")
    return value.astimezone(timezone.utc).isoformat()


def _datetime(value: object) -> datetime | None:
    if value in {None, ""}:
        return None
    return datetime.fromisoformat(str(value)).astimezone(timezone.utc)
