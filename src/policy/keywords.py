from __future__ import annotations

import re
from dataclasses import dataclass

from core.contracts import MessageEvent
from policy.config import PolicyConfig


@dataclass(frozen=True, slots=True)
class KeywordMatch:
    kind: str
    response: str = ""
    argument: str = ""


class KeywordRouter:
    COMMANDS = {"/help": "help", "/status": "status", "/stop": "stop", "/clear": "clear"}
    SUMMARY = re.compile(r"^/总结\s*(?:(\d+)\s*(?:天|日)?|(全部|所有))?$", re.IGNORECASE)

    def __init__(self, config: PolicyConfig):
        self.config = config

    def match(self, message: MessageEvent) -> KeywordMatch | None:
        text = message.text.strip()
        command = text.lower()
        if command in self.COMMANDS:
            return KeywordMatch(self.COMMANDS[command])
        summary = self.SUMMARY.fullmatch(text)
        if summary:
            argument = summary.group(1) or summary.group(2) or ""
            return KeywordMatch("summary", argument=argument)
        for marker in self.config.phrase_keywords:
            if text == marker:
                return KeywordMatch("phrase", argument=marker)
        if message.origin == "operator":
            return None
        for rule in self.config.keywords:
            if (text == rule.keyword if rule.mode == "exact" else rule.keyword in text):
                return KeywordMatch("reply", rule.response)
        return None
