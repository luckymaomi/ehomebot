from __future__ import annotations

from pathlib import Path
from string import Formatter
from typing import Any

from app.config.schema import DEFAULT_ANTI_RECALL_NOTICE, RuntimeSettings
from core.inbound_announce import DEFAULT_INBOUND_TTS_VOICE, INBOUND_TTS_SCOPES, InboundAnnounceSettings


def _bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() not in {"", "0", "false", "no", "off"}


def _anti_recall_notice(value: Any) -> str:
    template = str(DEFAULT_ANTI_RECALL_NOTICE if value is None else value).strip()
    if not template:
        raise ValueError("messages.anti_recall_notice 不能为空")
    try:
        fields = [field for _, field, _, _ in Formatter().parse(template) if field is not None]
    except ValueError as exc:
        raise ValueError("messages.anti_recall_notice 模板格式无效") from exc
    if any(field not in {"sender", "source_text"} for field in fields):
        raise ValueError("messages.anti_recall_notice 只支持 {sender} 和 {source_text}")
    return template


def _inbound_tts(raw: Any) -> InboundAnnounceSettings:
    if raw is None:
        return InboundAnnounceSettings()
    if not isinstance(raw, dict):
        raise ValueError("inbound_tts 必须是 TOML 表")
    scope = str(raw.get("scope", "personal") or "").strip() or "personal"
    if scope not in INBOUND_TTS_SCOPES:
        raise ValueError("inbound_tts.scope 只能是 personal、personal_and_group 或 allowlist")
    voice = str(raw.get("voice", DEFAULT_INBOUND_TTS_VOICE) or "").strip()
    if not voice:
        raise ValueError("inbound_tts.voice 不能为空")
    return InboundAnnounceSettings(
        enabled=_bool(raw.get("enabled"), True),
        scope=scope,
        voice=voice,
    )


def parse_runtime(raw: dict[str, Any], *, database_path: Path, crew_roster_path: Path) -> RuntimeSettings:
    runtime = raw.get("runtime") or {}
    delivery = raw.get("delivery") or {}
    history = raw.get("history") or {}
    ai = raw.get("ai") or {}
    features = raw.get("features") or {}
    universal_query = raw.get("universal_query") or {}
    training_arrangement = raw.get("training_arrangement") or {}
    messages = raw.get("messages") or {}
    inbound_tts = _inbound_tts(raw.get("inbound_tts"))
    ai_prefix = messages.get("ai_reply_prefix", "")
    thinking_notice = messages.get("ai_thinking_notice", "")
    anti_recall_notice = _anti_recall_notice(messages.get("anti_recall_notice"))
    skill_notice = messages.get("skill_loading_notice", "")
    skill_names = messages.get("skill_names") or {}
    if not isinstance(skill_names, dict):
        raise ValueError("messages.skill_names 必须是 TOML 表")
    if not isinstance(ai, dict):
        raise ValueError("ai 必须是 TOML 表")
    execution_mode = str(ai.get("execution_mode", "direct_chat") or "").strip()
    if execution_mode not in {"agent", "direct_chat"}:
        raise ValueError("ai.execution_mode 只能是 agent 或 direct_chat")
    return RuntimeSettings(
        version="0.0.1",
        context_limit=max(256, int(runtime.get("context_limit", 128000))),
        max_reply_chars=max(100, int(delivery.get("max_reply_chars", 500))),
        max_attempts=max(1, int(delivery.get("max_attempts", 3))),
        retry_base_seconds=max(0.0, float(delivery.get("retry_base_seconds", 1.0))),
        database_path=database_path,
        summary_days_default=max(1, int(history.get("summary_days_default", 3))),
        recent_history_messages=max(0, int(history.get("recent_history_messages", 10))),
        short_memory_messages=max(1, int(history.get("short_memory_messages", 2000))),
        group_stats_days=min(180, max(1, int(history.get("group_stats_days", 7)))),
        history_enabled=_bool(features.get("history_enabled"), False),
        anti_recall_enabled=_bool(features.get("anti_recall_enabled"), True),
        universal_query_enabled=_bool(features.get("universal_query_enabled"), True),
        universal_query_base_url=str(
            universal_query.get(
                "base_url",
                "http://127.0.0.1:4567/api-docs/api/universal-query/v1",
            )
            or ""
        ).strip().rstrip("/"),
        universal_query_timeout_seconds=max(0.1, float(universal_query.get("timeout_seconds", 20.0))),
        universal_query_poll_seconds=max(0.05, float(universal_query.get("poll_seconds", 0.5))),
        universal_query_poll_timeout_seconds=max(1.0, float(universal_query.get("poll_timeout_seconds", 120.0))),
        training_arrangement_base_url=str(
            training_arrangement.get(
                "base_url",
                "http://127.0.0.1:4567/apps/http-training-arrangement-helper",
            )
            or ""
        ).strip().rstrip("/"),
        training_arrangement_timeout_seconds=max(0.1, float(training_arrangement.get("timeout_seconds", 20.0))),
        training_arrangement_poll_seconds=max(0.05, float(training_arrangement.get("poll_seconds", 1.0))),
        training_arrangement_poll_timeout_seconds=max(1.0, float(training_arrangement.get("poll_timeout_seconds", 180.0))),
        crew_roster_path=crew_roster_path,
        ai_execution_mode=execution_mode,
        ai_reply_prefix=str(ai_prefix if ai_prefix is not None else "").strip(),
        ai_thinking_notice=str(thinking_notice if thinking_notice is not None else "").strip(),
        anti_recall_notice=anti_recall_notice,
        skill_loading_notice=str(skill_notice if skill_notice is not None else "").strip(),
        skill_display_names={
            str(name).strip(): str(display_name).strip()
            for name, display_name in skill_names.items()
            if str(name).strip() and str(display_name).strip()
        },
        inbound_tts=inbound_tts,
    )
