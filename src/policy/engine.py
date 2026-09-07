from __future__ import annotations

from dataclasses import dataclass

from core.contracts import CanonicalMessage
from policy.config import PolicyConfig


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    route: str
    reason: str = ""


class PolicyEngine:
    def __init__(self, config: PolicyConfig, *, entertainment_keywords=()):
        self.config = config
        self.entertainment_keywords = frozenset(str(value) for value in entertainment_keywords)

    def evaluate(self, message: CanonicalMessage) -> PolicyDecision:
        if message.origin == "automation":
            return PolicyDecision("ignore", "automation_echo")
        if message.conversation.conversation_type == "personal":
            allowed = message.conversation.conversation_id in self.config.personal_ids
        else:
            allowed = message.conversation.conversation_id in self.config.group_ids
        if not allowed:
            return PolicyDecision("ignore", "not_whitelisted")
        if message.origin == "operator":
            return PolicyDecision("command", "operator_control")
        if (
            message.conversation.conversation_type == "group"
            and not message.mentioned_bot
            and message.text.strip() not in self.entertainment_keywords
        ):
            return PolicyDecision("ignore", "mention_required")
        if message.text.strip().startswith("/"):
            return PolicyDecision("command", "remote_command")
        return PolicyDecision("ai" if self.config.ai_enabled else "ignore", "ai_enabled" if self.config.ai_enabled else "ai_disabled")
