from __future__ import annotations

import tomllib
from pathlib import Path

from app.config.allowlist import read_allowlist
from app.config.models import parse_models
from app.config.policy import parse_policy
from app.config.runtime import parse_runtime
from app.config.schema import AppConfig


DEFAULT_HOME = Path(".ehomebot")


def load_config(
    path: str | Path | None = None,
    *,
    home: str | Path | None = None,
    account_id: str = "",
) -> AppConfig:
    app_home = Path(home) if home else (Path(path).parent if path else DEFAULT_HOME)
    config_path = Path(path) if path else app_home / "settings.toml"
    settings_raw = _load_toml(config_path)
    if not isinstance(settings_raw, dict):
        raise ValueError("设置根节点必须是 TOML 表")
    models_path = app_home / "models.toml"
    models_raw = _load_toml(models_path)
    if not isinstance(models_raw, dict):
        raise ValueError("模型设置根节点必须是 TOML 表")
    account_dir = app_home / "accounts" / account_id if account_id else None
    allowlist = read_allowlist(account_dir / "allowlist.toml") if account_dir else {}
    database_path = account_dir / "runtime.sqlite3" if account_dir else Path(":memory:")
    return AppConfig(
        runtime=parse_runtime(
            settings_raw,
            database_path=database_path,
            crew_roster_path=app_home / "crew_roster.json",
        ),
        policy=parse_policy(settings_raw, allowlist),
        models=parse_models(models_raw, prompt_raw=settings_raw.get("prompt")),
    )


def _load_toml(path: Path) -> dict:
    if not path.is_file():
        return {}
    with path.open("rb") as stream:
        value = tomllib.load(stream)
    if not isinstance(value, dict):
        raise ValueError(f"TOML 根节点必须是表：{path}")
    return value
