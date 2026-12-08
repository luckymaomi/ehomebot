from __future__ import annotations

import threading
from dataclasses import dataclass, field

from core.contracts import ConversationKey
from universal_query.contracts import PreparedLock


@dataclass(frozen=True, slots=True)
class PendingLock:
    request: PreparedLock
    expires_at: float
    source_timestamp: float
    preview_delivery_ids: tuple[str, ...]


@dataclass
class Conversation:
    key: ConversationKey
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    pending_locks: dict[str, PendingLock] = field(default_factory=dict, repr=False)


class ConversationStore:
    def __init__(self):
        self._items: dict[ConversationKey, Conversation] = {}
        self._guard = threading.Lock()

    def get(self, key: ConversationKey) -> Conversation:
        with self._guard:
            return self._items.setdefault(key, Conversation(key))
