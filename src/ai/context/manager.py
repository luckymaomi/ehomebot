from __future__ import annotations

from dataclasses import dataclass

from core.contracts import ConversationKey, HistoryMessage


@dataclass(frozen=True, slots=True)
class ContextSnapshot:
    """Measured model context assembled for one conversation."""

    conversation: ConversationKey
    messages: tuple[HistoryMessage, ...]
    budget_tokens: int
    estimated_tokens: int
    compressed: bool = False
    omitted_messages: int = 0


class ContextManager:
    """Combines history and short-term memory under an explicit token budget."""

    def __init__(self, history, memory, *, budget_tokens: int = 128000, history_limit: int = 10,
                 memory_limit: int = 2000, max_context_messages: int = 10000):
        self.history = history
        self.memory = memory
        self.budget_tokens = max(256, int(budget_tokens))
        self.history_limit = max(0, int(history_limit))
        self.memory_limit = max(0, int(memory_limit))
        self.max_context_messages = max(0, int(max_context_messages))

    @staticmethod
    def estimate_tokens(messages: tuple[HistoryMessage, ...]) -> int:
        chars = sum(len(item.text or "") + len(item.sender_name or "") + 32 for item in messages)
        return max(1, (chars + 3) // 4) if messages else 0

    def build(self, conversation: ConversationKey, *, exclude_message_id: str = "") -> ContextSnapshot:
        values = []
        if self.history_limit:
            values.extend(self.history.load_recent(conversation, self.history_limit))
        if self.memory_limit:
            values.extend(self.memory.snapshot(conversation, limit=self.memory_limit).messages)
        unique: dict[str, HistoryMessage] = {}
        for item in sorted(values, key=lambda value: value.sent_at):
            if item.message_id != exclude_message_id:
                unique.setdefault(item.message_id, item)
        ordered = list(unique.values())[-self.max_context_messages:] if self.max_context_messages else []
        original_count = len(ordered)
        while ordered and self.estimate_tokens(tuple(ordered)) > self.budget_tokens:
            ordered.pop(0)
        omitted = original_count - len(ordered)
        if omitted and ordered:
            marker = HistoryMessage(
                conversation,
                f"context-compression:{conversation.value}",
                "system",
                "EhomeBot Memory",
                f"[上下文压缩] 已省略较早的 {omitted} 条消息，保留最近内容继续对话。",
                ordered[0].sent_at,
                "system",
            )
            candidate = [marker, *ordered]
            while len(candidate) > 1 and self.estimate_tokens(tuple(candidate)) > self.budget_tokens:
                candidate.pop(1)
            ordered = candidate
        return ContextSnapshot(
            conversation,
            tuple(ordered),
            self.budget_tokens,
            self.estimate_tokens(tuple(ordered)),
            compressed=omitted > 0,
            omitted_messages=omitted,
        )
