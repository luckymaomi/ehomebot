from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field

from core.contracts import ConversationKey


@dataclass(frozen=True, slots=True)
class ActiveTurn:
    turn_id: str
    conversation: ConversationKey
    cancelled: threading.Event = field(default_factory=threading.Event, compare=False, repr=False)


class TurnRegistry:
    """Owns the currently cancellable generation for each conversation."""

    def __init__(self):
        self._active: dict[ConversationKey, ActiveTurn] = {}
        self._guard = threading.Lock()

    def begin(self, conversation: ConversationKey) -> ActiveTurn:
        turn = ActiveTurn(uuid.uuid4().hex, conversation)
        with self._guard:
            if conversation in self._active:
                raise RuntimeError("当前会话已有正在生成的回复")
            self._active[conversation] = turn
        return turn

    def cancel(self, conversation: ConversationKey) -> bool:
        with self._guard:
            turn = self._active.get(conversation)
            if turn is None or turn.cancelled.is_set():
                return False
            turn.cancelled.set()
            return True

    def finish(self, turn: ActiveTurn) -> None:
        with self._guard:
            if self._active.get(turn.conversation) is turn:
                self._active.pop(turn.conversation, None)

    def active(self, conversation: ConversationKey) -> bool:
        with self._guard:
            turn = self._active.get(conversation)
            return bool(turn and not turn.cancelled.is_set())

    def cancel_all(self) -> None:
        with self._guard:
            for turn in self._active.values():
                turn.cancelled.set()
