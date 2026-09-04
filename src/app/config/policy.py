from __future__ import annotations

from typing import Any

from policy.config import GroupRule, KeywordRule, PolicyConfig


def _bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"", "0", "false", "no", "off"}


def parse_policy(raw: dict[str, Any]) -> PolicyConfig:
    groups = {
        str(key): GroupRule(enabled=_bool(value.get("enabled"), True), require_mention=_bool(value.get("require_mention"), False))
        for key, value in (raw.get("groups") or {}).items()
        if isinstance(value, dict)
    }
    keywords = tuple(
        KeywordRule(str(item.get("keyword")), str(item.get("response", "")), str(item.get("mode", "contains")))
        for item in (raw.get("keywords") or [])
        if isinstance(item, dict) and item.get("keyword")
    )
    return PolicyConfig(
        whitelist=frozenset(map(str, raw.get("whitelist", []))),
        blacklist=frozenset(map(str, raw.get("blacklist", []))),
        administrators=frozenset(map(str, raw.get("administrators", []))),
        groups=groups,
        keywords=keywords,
        ai_enabled=_bool(raw.get("ai_enabled"), True),
        summary_keywords=tuple(map(str, raw.get("summary_keywords", ["总结", "消息总结", "聊天总结"]))),
        phrase_keywords=tuple(map(str, raw.get("phrase_keywords", ["舔狗日记"]))),
    )
