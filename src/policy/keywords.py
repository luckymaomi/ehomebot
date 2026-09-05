from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from core.contracts import MessageEvent
from policy.config import PolicyConfig


@dataclass(frozen=True, slots=True)
class KeywordMatch:
    kind: str
    response: str = ""
    argument: str = ""


class KeywordRouter:
    COMMAND = re.compile(r"^/(help|status|stop|clear)\s*$", re.IGNORECASE)
    SUMMARY = re.compile(r"^/总结\s+(?:(\d+)\s*(?:天|日)|(全部|所有))\s*$", re.IGNORECASE)
    WORK = re.compile(r"^/work(?:\s+(.+))?$", re.IGNORECASE | re.DOTALL)

    def __init__(self, config: PolicyConfig, *, entertainment_routes: Mapping[str, str] | None = None):
        self.config = config
        self.entertainment_routes = dict(entertainment_routes or {})

    def match(self, message: MessageEvent) -> KeywordMatch | None:
        text = message.text.strip()
        command = self.COMMAND.fullmatch(text)
        if command:
            return KeywordMatch(command.group(1).lower())
        summary = self.SUMMARY.fullmatch(text)
        if summary:
            argument = summary.group(1) or summary.group(2) or ""
            return KeywordMatch("summary", argument=argument)
        work = self.WORK.fullmatch(text)
        if work:
            return KeywordMatch("work", argument=(work.group(1) or "").strip())
        route = self.entertainment_routes.get(text)
        if route:
            return KeywordMatch(route, argument=text)
        if text.startswith("/"):
            return None
        if message.origin == "operator":
            return None
        for rule in self.config.keywords:
            if (text == rule.keyword if rule.mode == "exact" else rule.keyword in text):
                return KeywordMatch("reply", rule.response)
        return None
