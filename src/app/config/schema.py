from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ai.models.catalog import ModelCatalog
from policy.config import PolicyConfig


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    version: str = "0.1.0"
    bot_id: str = ""
    bot_name: str = "EhomeBot"
    context_limit: int = 128000
    max_reply_chars: int = 500
    max_attempts: int = 3
    retry_base_seconds: float = 1.0
    database_path: Path = Path(".ehomebot/runtime.db")
    summary_days_default: int = 3
    summary_max_messages: int = 10000


@dataclass(frozen=True, slots=True)
class AppConfig:
    runtime: RuntimeSettings = field(default_factory=RuntimeSettings)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    models: ModelCatalog = field(default_factory=ModelCatalog)

    @property
    def version(self) -> str:
        return self.runtime.version

    @property
    def bot_id(self) -> str:
        return self.runtime.bot_id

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
