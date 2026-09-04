from __future__ import annotations

import threading
from dataclasses import dataclass, field

from core.contracts import ConversationKey, HistoryMessage, InboundMessage


@dataclass
class Conversation:
    key: ConversationKey
    messages: list[HistoryMessage] = field(default_factory=list)
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def append_inbound(self, message: InboundMessage) -> HistoryMessage:
        item = HistoryMessage(self.key, message.message_id, message.sender_id, message.sender_name, message.text, message.sent_at, "user", message.message_type, message.attachments)
        self.messages.append(item)
        return item

    def append_assistant(self, request_id: str, text: str) -> HistoryMessage:
        from datetime import datetime, timezone
        item = HistoryMessage(self.key, request_id, "bot", "EhomeBot", text, datetime.now(timezone.utc), "assistant")
        self.messages.append(item)
        return item

    def clear(self):
        self.messages.clear()

    def window(self, limit: int):
        return tuple(self.messages[-max(1, limit):])


class ConversationStore:
    def __init__(self):
        self._items: dict[ConversationKey, Conversation] = {}
        self._guard = threading.Lock()

    def get(self, key: ConversationKey) -> Conversation:
        with self._guard:
            return self._items.setdefault(key, Conversation(key))
