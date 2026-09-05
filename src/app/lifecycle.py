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
        self._lock = RLock()

    @property
    def state(self) -> LifecycleState:
        with self._lock:
            return self._state

    def transition(self, state: LifecycleState) -> LifecycleState:
        with self._lock:
            self._state = state
            return state
