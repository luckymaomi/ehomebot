from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from core.contracts import CanonicalMessage
from policy.config import PolicyConfig
from universal_query.parser import UniversalQueryParser


@dataclass(frozen=True, slots=True)
class KeywordMatch:
    kind: str
    response: str = ""
    argument: str = ""


class KeywordRouter:
    COMMANDS = {
        "菜单": "help",
        "状态": "status",
        "停止": "stop",
        "清空": "clear",
    }
    SUMMARY = re.compile(r"^总结\s+(?:(\d+)\s*(?:天|日)|(全部))\s*$", re.IGNORECASE)
    GROUP_ACTIVITY = {
        "龙王统计": "group_activity_desc",
        "潜水统计": "group_activity_asc",
    }
    TRAINING_STATS = "统计 航线检查"

    def __init__(self, config: PolicyConfig, *, entertainment_routes: Mapping[str, str] | None = None, entertainment_matcher=None):
        self.config = config
        self.entertainment_routes = dict(entertainment_routes or {})
        self.entertainment_matcher = entertainment_matcher

    def match(self, message: CanonicalMessage) -> KeywordMatch | None:
        text = message.text.strip()
        command = self.COMMANDS.get(text)
        if command:
            return KeywordMatch(command)
        summary = self.SUMMARY.fullmatch(text)
        if summary:
            argument = summary.group(1) or summary.group(2) or ""
            return KeywordMatch("summary", argument=argument)
        group_activity = self.GROUP_ACTIVITY.get(text)
        if group_activity:
            return KeywordMatch(group_activity)
        if text == self.TRAINING_STATS:
            return KeywordMatch("training_stats")
        if UniversalQueryParser.is_candidate(text):
            return KeywordMatch("universal_query", argument=text)
        route = self.entertainment_routes.get(text)
        if route:
            return KeywordMatch(route)
        if self.entertainment_matcher is not None:
            matched = self.entertainment_matcher(text)
            if matched is not None:
                route, argument = matched
                return KeywordMatch(route, argument=argument)
        if text.startswith("/"):
            return None
        if message.origin == "operator":
            return None
        for rule in self.config.keywords:
            if (text == rule.keyword if rule.mode == "exact" else rule.keyword in text):
                return KeywordMatch("reply", rule.response)
        return None
