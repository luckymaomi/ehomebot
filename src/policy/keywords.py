from __future__ import annotations

from dataclasses import dataclass

from core.contracts import InboundMessage
from policy.config import PolicyConfig


@dataclass(frozen=True, slots=True)
class KeywordMatch:
    kind: str
    response: str = ""
    argument: str = ""


class KeywordRouter:
    COMMANDS = {"/help": "help", "/status": "status", "/stop": "stop", "/new": "new", "/clear": "clear", "/总结": "summary", "/summary": "summary", "/summarize": "summary"}

    def __init__(self, config: PolicyConfig):
        self.config = config

    def match(self, message: InboundMessage) -> KeywordMatch | None:
        text = message.text.strip()
        command = text.split(maxsplit=1)[0].lower() if text else ""
        if command in self.COMMANDS:
            return KeywordMatch(self.COMMANDS[command], argument=text[len(command):].strip())
        for marker in self.config.phrase_keywords:
            if text == marker:
                return KeywordMatch("phrase", argument=marker)
        for rule in self.config.keywords:
            if (text == rule.keyword if rule.mode == "exact" else rule.keyword in text):
                return KeywordMatch("reply", rule.response)
        for marker in self.config.summary_keywords:
            if text.startswith(marker):
                return KeywordMatch("summary", argument=text[len(marker):].strip())
        return None
