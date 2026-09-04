from __future__ import annotations

from dataclasses import dataclass

from core.contracts import InboundMessage
from policy.config import PolicyConfig


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    route: str
    reason: str = ""


class PolicyEngine:
    def __init__(self, config: PolicyConfig, *, bot_id: str = ""):
        self.config, self.bot_id = config, bot_id

    def evaluate(self, message: InboundMessage) -> PolicyDecision:
        if message.is_from_bot or (self.bot_id and message.sender_id == self.bot_id):
            return PolicyDecision("ignore", "bot_message")
        if message.sender_id in self.config.blacklist or message.conversation.value in self.config.blacklist:
            return PolicyDecision("ignore", "blacklist")
        if self.config.whitelist and message.sender_id not in self.config.whitelist and message.conversation.value not in self.config.whitelist and message.sender_id not in self.config.administrators:
            return PolicyDecision("ignore", "not_whitelisted")
        group = self.config.groups.get(message.conversation.conversation_id) if message.conversation.conversation_type == "group" else None
        if group and not group.enabled and message.sender_id not in self.config.administrators:
            return PolicyDecision("ignore", "group_disabled")
        if message.text.strip().startswith("/"):
            return PolicyDecision("admin" if message.sender_id in self.config.administrators else "command", "command")
        if group and group.require_mention and not message.mentioned_bot:
            return PolicyDecision("ignore", "mention_required")
        return PolicyDecision("ai" if self.config.ai_enabled else "ignore", "ai_enabled" if self.config.ai_enabled else "ai_disabled")
