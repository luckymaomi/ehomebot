from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class GroupRule:
    enabled: bool = True
    require_mention: bool = False


@dataclass(frozen=True, slots=True)
class KeywordRule:
    keyword: str
    response: str
    mode: str = "contains"


@dataclass(frozen=True, slots=True)
class PolicyConfig:
    whitelist: frozenset[str] = frozenset()
    blacklist: frozenset[str] = frozenset()
    administrators: frozenset[str] = frozenset()
    groups: dict[str, GroupRule] = field(default_factory=dict)
    keywords: tuple[KeywordRule, ...] = ()
    ai_enabled: bool = True
    summary_keywords: tuple[str, ...] = ("总结", "消息总结", "聊天总结")
    phrase_keywords: tuple[str, ...] = ("舔狗日记",)
