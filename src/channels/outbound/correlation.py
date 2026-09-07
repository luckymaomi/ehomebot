from __future__ import annotations

import hashlib
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from core.contracts import ConversationKey, DeliveryEnvelope


@dataclass(frozen=True, slots=True)
class ExpectedOutbound:
    delivery_id: str
    expires_at: float


class OutboundCorrelation:
    """Correlates observed SENDMSG records with Runtime-owned deliveries."""

    def __init__(self, *, ttl_seconds: float = 300.0, clock=time.monotonic):
        self.ttl_seconds = max(1.0, float(ttl_seconds))
        self.clock = clock
        self._items: dict[tuple[str, str], deque[ExpectedOutbound]] = defaultdict(deque)
        self._guard = threading.Lock()

    def register(self, request: DeliveryEnvelope) -> None:
        key = self._key(request.conversation, request.text)
        with self._guard:
            self._prune()
            self._items[key] = deque(
                item for item in self._items[key] if item.delivery_id != request.delivery_id
            )
            self._items[key].append(ExpectedOutbound(request.delivery_id, self.clock() + self.ttl_seconds))

    def consume(self, conversation: ConversationKey, text: str) -> str | None:
        key = self._key(conversation, text)
        with self._guard:
            self._prune()
            values = self._items.get(key)
            if not values:
                return None
            match = values.popleft()
            if not values:
                self._items.pop(key, None)
            return match.delivery_id

    def discard(self, request: DeliveryEnvelope) -> None:
        key = self._key(request.conversation, request.text)
        with self._guard:
            values = self._items.get(key)
            if not values:
                return
            remaining = deque(item for item in values if item.delivery_id != request.delivery_id)
            if remaining:
                self._items[key] = remaining
            else:
                self._items.pop(key, None)

    def _prune(self) -> None:
        now = self.clock()
        for key, values in list(self._items.items()):
            remaining = deque(item for item in values if item.expires_at > now)
            if remaining:
                self._items[key] = remaining
            else:
                self._items.pop(key, None)

    @staticmethod
    def _key(conversation: ConversationKey, text: str) -> tuple[str, str]:
        digest = hashlib.sha256(str(text).encode("utf-8")).hexdigest()
        return conversation.value, digest
