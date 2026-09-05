from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AllowlistEntry:
    """One human-editable conversation entry."""

    id: str
    name: str = ""
    note: str = ""
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class KeywordRule:
    keyword: str
    response: str
    mode: str = "contains"


@dataclass(frozen=True, slots=True)
class PolicyConfig:
    personal_allowlist: tuple[AllowlistEntry, ...] = ()
    group_allowlist: tuple[AllowlistEntry, ...] = ()
    keywords: tuple[KeywordRule, ...] = ()
    ai_enabled: bool = True
    phrase_keywords: tuple[str, ...] = ("舔狗日记",)

    @property
    def personal_ids(self) -> frozenset[str]:
        return frozenset(entry.id for entry in self.personal_allowlist if entry.enabled)

    @property
    def group_ids(self) -> frozenset[str]:
        return frozenset(entry.id for entry in self.group_allowlist if entry.enabled)
