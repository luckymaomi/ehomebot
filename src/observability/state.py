from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True, slots=True)
class RuntimeSnapshot:
    state: str
    active_model: str
    pending_deliveries: int
    captured_at: datetime


def snapshot(application) -> RuntimeSnapshot:
    runtime = application.runtime
    return RuntimeSnapshot(application.lifecycle.state.value, runtime.ai.active_model, len(runtime.delivery.pending()), datetime.now(timezone.utc))
