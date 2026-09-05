from __future__ import annotations

from enum import Enum
from threading import RLock


class LifecycleState(str, Enum):
    STARTING = "starting"
    WAITING_FOR_EIM = "waiting_for_eim"
    ONLINE = "online"
    DISCONNECTED = "disconnected"
    STOPPING = "stopping"
    STOPPED = "stopped"


class Lifecycle:
    def __init__(self):
        self._state = LifecycleState.STOPPED
        self._stop_reason = ""
        self._lock = RLock()

    @property
    def state(self) -> LifecycleState:
        with self._lock:
            return self._state

    @property
    def stop_reason(self) -> str:
        with self._lock:
            return self._stop_reason

    def transition(self, state: LifecycleState, *, reason: str = "") -> LifecycleState:
        with self._lock:
            if reason and not self._stop_reason:
                self._stop_reason = str(reason)
            self._state = state
            return state
