from __future__ import annotations

import threading
from dataclasses import dataclass, field

from core.contracts import ConversationKey


@dataclass
class Conversation:
    key: ConversationKey
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)


class ConversationStore:
    def __init__(self):
        self._items: dict[ConversationKey, Conversation] = {}
        self._guard = threading.Lock()

    def get(self, key: ConversationKey) -> Conversation:
        with self._guard:
            return self._items.setdefault(key, Conversation(key))
