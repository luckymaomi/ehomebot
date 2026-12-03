from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ai.models.catalog import ModelCatalog
from core.inbound_announce import InboundAnnounceSettings
from policy.config import PolicyConfig

DEFAULT_ANTI_RECALL_NOTICE = "检测到 {sender} 撤回了一条消息，内容为：{source_text}。撤回无效，已截图保存"


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    version: str = "0.0.1"
    context_limit: int = 128000
    max_reply_chars: int = 500
    max_attempts: int = 3
    retry_base_seconds: float = 1.0
    database_path: Path = Path(":memory:")
    summary_days_default: int = 3
    recent_history_messages: int = 10
    short_memory_messages: int = 2000
    group_stats_days: int = 7
    history_enabled: bool = False
    anti_recall_enabled: bool = True
    universal_query_enabled: bool = True
    universal_query_base_url: str = "http://127.0.0.1:4567/api-docs/api/universal-query/v1"
    universal_query_timeout_seconds: float = 20.0
    universal_query_poll_seconds: float = 0.5
    universal_query_poll_timeout_seconds: float = 120.0
    training_arrangement_base_url: str = "http://127.0.0.1:4567/apps/http-training-arrangement-helper"
    training_arrangement_timeout_seconds: float = 20.0
    training_arrangement_poll_seconds: float = 1.0
    training_arrangement_poll_timeout_seconds: float = 180.0
    crew_roster_path: Path = Path(".ehomebot/crew_roster.json")
    ai_execution_mode: str = "agent"
    ai_reply_prefix: str = ""
    ai_thinking_notice: str = ""
    anti_recall_notice: str = DEFAULT_ANTI_RECALL_NOTICE
    skill_loading_notice: str = ""
    skill_display_names: Mapping[str, str] = field(default_factory=dict)
    inbound_tts: InboundAnnounceSettings = field(default_factory=InboundAnnounceSettings)


@dataclass(frozen=True, slots=True)
class AppConfig:
    runtime: RuntimeSettings = field(default_factory=RuntimeSettings)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    models: ModelCatalog = field(default_factory=ModelCatalog)

    @property
    def version(self) -> str:
        return self.runtime.version

    @property
    def context_limit(self) -> int:
        return self.runtime.context_limit

    @property
    def max_reply_chars(self) -> int:
        return self.runtime.max_reply_chars

    @property
    def max_attempts(self) -> int:
        return self.runtime.max_attempts

    @property
    def retry_base_seconds(self) -> float:
        return self.runtime.retry_base_seconds

    @property
    def database_path(self) -> Path:
        return self.runtime.database_path

    @property
    def active_model(self) -> str:
        return self.models.active_model
