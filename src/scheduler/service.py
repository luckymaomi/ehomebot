from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass
class ScheduledJob:
    job_id: str
    conversation: object
    text: str
    run_at: datetime
    repeat_seconds: float | None = None
    enabled: bool = True


class Scheduler:
    def __init__(self):
        self._jobs, self._lock = {}, threading.RLock()

    def create(self, conversation, text, run_at, *, repeat_seconds=None, job_id=None):
        job = ScheduledJob(job_id or uuid.uuid4().hex, conversation, text, run_at, repeat_seconds)
        with self._lock:
            self._jobs[job.job_id] = job
        return job

    def cancel(self, job_id):
        with self._lock:
            return self._jobs.pop(job_id, None) is not None

    def list(self):
        with self._lock:
            return list(self._jobs.values())

    def run_due(self, enqueue):
        now, emitted = datetime.now(timezone.utc), []
        with self._lock:
            for job in list(self._jobs.values()):
                if not job.enabled or job.run_at > now:
                    continue
                due_at = job.run_at
                enqueue(
                    job.conversation,
                    job.text,
                    scheduled=True,
                    source_message_id=f"schedule:{job.job_id}:{due_at.isoformat()}",
                )
                emitted.append(job.job_id)
                if job.repeat_seconds and job.repeat_seconds > 0:
                    while job.run_at <= now:
                        job.run_at += timedelta(seconds=job.repeat_seconds)
                else:
                    job.enabled = False
        return emitted
