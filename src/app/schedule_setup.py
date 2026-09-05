from __future__ import annotations

from core.contracts import ConversationKey
from scheduler.service import Scheduler


def build_scheduler(settings) -> Scheduler:
    scheduler = Scheduler()
    for item in settings.jobs:
        job = scheduler.create(
            ConversationKey(item.conversation_type, item.conversation_id),
            item.text,
            item.run_at,
            repeat_seconds=item.repeat_seconds,
            job_id=item.job_id,
        )
        job.enabled = item.enabled
    return scheduler
