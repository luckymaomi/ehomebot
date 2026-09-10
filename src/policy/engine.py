from __future__ import annotations

import re
from dataclasses import replace
from dataclasses import dataclass

from core.contracts import CanonicalMessage
from policy.config import PolicyConfig


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    route: str
    reason: str = ""


class PolicyEngine:
    _PERSONAL_AI_QUESTION = re.compile(r"^\s*问[\t ]+(.+?)\s*$")

    def __init__(self, config: PolicyConfig):
        self.config = config

    def evaluate(self, message: CanonicalMessage, *, fixed_keyword: bool = False) -> PolicyDecision:
        if message.origin == "automation":
            return PolicyDecision("ignore", "automation_echo")
        if not self.is_allowlisted(message):
            return PolicyDecision("ignore", "not_whitelisted")
        if fixed_keyword and message.origin == "operator":
            return PolicyDecision("command", "operator_control")
        if message.text.strip().startswith("/"):
            return PolicyDecision("command", "remote_command")
        if fixed_keyword:
            return PolicyDecision("fixed", "fixed_keyword")
        if message.conversation.conversation_type == "personal":
            if not self.is_personal_ai_question(message):
                return PolicyDecision("ignore", "personal_question_required")
        if (
            message.conversation.conversation_type == "group"
            and not message.mentioned_bot
        ):
            return PolicyDecision("ignore", "mention_required")
        return PolicyDecision("ai" if self.config.ai_enabled else "ignore", "ai_enabled" if self.config.ai_enabled else "ai_disabled")

    def is_personal_ai_question(self, message: CanonicalMessage) -> bool:
        return (
            message.conversation.conversation_type == "personal"
            and self._PERSONAL_AI_QUESTION.fullmatch(message.text) is not None
        )

    def message_for_ai(self, message: CanonicalMessage) -> CanonicalMessage:
        """Remove the required private-chat AI prefix before model dispatch."""
        if message.conversation.conversation_type != "personal":
            return message
        match = self._PERSONAL_AI_QUESTION.fullmatch(message.text)
        return replace(message, text=match.group(1)) if match is not None else message

    def is_allowlisted(self, message: CanonicalMessage) -> bool:
        if message.conversation.conversation_type == "personal":
            return message.conversation.conversation_id in self.config.personal_ids
        return message.conversation.conversation_id in self.config.group_ids
