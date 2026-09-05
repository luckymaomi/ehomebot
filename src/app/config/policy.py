from __future__ import annotations

from typing import Any

from policy.config import AllowlistEntry, KeywordRule, PolicyConfig


def _bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"", "0", "false", "no", "off"}


def _entries(raw: Any) -> tuple[AllowlistEntry, ...]:
    values = raw if isinstance(raw, list) else []
    entries: list[AllowlistEntry] = []
    for item in values:
        if isinstance(item, str) and item.strip():
            entries.append(AllowlistEntry(id=item.strip()))
            continue
        if not isinstance(item, dict) or not str(item.get("id", "")).strip():
            continue
        entries.append(
            AllowlistEntry(
                id=str(item["id"]).strip(),
                name=str(item.get("name", "")),
                note=str(item.get("note", "")),
                enabled=_bool(item.get("enabled"), True),
            )
        )
    return tuple(entries)


def parse_policy(raw: dict[str, Any], allowlist: dict[str, Any] | None = None) -> PolicyConfig:
    allowlist = allowlist if isinstance(allowlist, dict) else {}
    features = raw.get("features") or {}
    keywords = tuple(
        KeywordRule(str(item.get("keyword")), str(item.get("response", "")), str(item.get("mode", "contains")))
        for item in (features.get("keywords") or [])
        if isinstance(item, dict) and item.get("keyword")
    )
    return PolicyConfig(
        personal_allowlist=_entries(allowlist.get("personal")),
        group_allowlist=_entries(allowlist.get("groups")),
        keywords=keywords,
        ai_enabled=_bool(features.get("ai_enabled"), True),
        phrase_keywords=tuple(map(str, features.get("phrase_keywords", ["舔狗日记"]))),
    )
