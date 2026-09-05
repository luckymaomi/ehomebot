from __future__ import annotations

import json
from pathlib import Path

from app.config.allowlist import read_allowlist
from app.config.models import parse_models
from app.config.policy import parse_policy
from app.config.runtime import parse_runtime
from app.config.scheduler import parse_scheduler
from app.config.schema import AppConfig


DEFAULT_HOME = Path(".ehomebot")


def load_config(
    path: str | Path | None = None,
    *,
    home: str | Path | None = None,
    account_id: str = "",
) -> AppConfig:
    app_home = Path(home) if home else DEFAULT_HOME
    config_path = Path(path) if path else app_home / "settings.json"
    raw = json.loads(config_path.read_text(encoding="utf-8-sig")) if config_path.is_file() else {}
    if not isinstance(raw, dict):
        raise ValueError("配置根节点必须是 JSON 对象")
    account_dir = app_home / "accounts" / account_id if account_id else None
    allowlist = read_allowlist(account_dir / "allowlist.json") if account_dir else {}
    database_path = account_dir / "runtime.sqlite3" if account_dir else Path(":memory:")
    return AppConfig(
        runtime=parse_runtime(raw, database_path=database_path),
        policy=parse_policy(raw, allowlist),
        models=parse_models(raw),
        scheduler=parse_scheduler(raw),
    )
