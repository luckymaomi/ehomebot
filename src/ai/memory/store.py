from __future__ import annotations

import threading
from dataclasses import dataclass

from core.contracts import ConversationKey, HistoryMessage


@dataclass(frozen=True, slots=True)
class MemorySnapshot:
    """A bounded view of one conversation's short-term memory."""

    conversation: ConversationKey
    messages: tuple[HistoryMessage, ...]


class ShortTermMemory:
    """Stores recent visible turns independently for each conversation."""

    def __init__(self, *, max_messages: int = 2000):
        self.max_messages = max(1, int(max_messages))
        self._items: dict[ConversationKey, list[HistoryMessage]] = {}
        self._locks: dict[ConversationKey, threading.RLock] = {}
        self._guard = threading.Lock()

    def _lock(self, conversation: ConversationKey) -> threading.RLock:
        with self._guard:
            return self._locks.setdefault(conversation, threading.RLock())

    def add(self, message: HistoryMessage) -> None:
        lock = self._lock(message.conversation)
        with lock:
            values = self._items.setdefault(message.conversation, [])
            if any(item.message_id == message.message_id for item in values):
                return
            values.append(message)
            if len(values) > self.max_messages:
                del values[: len(values) - self.max_messages]

    def snapshot(self, conversation: ConversationKey, *, limit: int | None = None) -> MemorySnapshot:
        if limit is not None and int(limit) <= 0:
            return MemorySnapshot(conversation, ())
        lock = self._lock(conversation)
        with lock:
            values = tuple(self._items.get(conversation, ()))
        size = self.max_messages if limit is None else int(limit)
        return MemorySnapshot(conversation, values[-size:])

    def clear(self, conversation: ConversationKey) -> None:
        lock = self._lock(conversation)
        with lock:
            self._items.pop(conversation, None)
