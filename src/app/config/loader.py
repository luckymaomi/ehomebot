from __future__ import annotations

import json
from pathlib import Path

from app.config.models import parse_models
from app.config.policy import parse_policy
from app.config.runtime import parse_runtime
from app.config.schema import AppConfig


def load_config(path: str | Path | None = None) -> AppConfig:
    config_path = Path(path or "config/ehomebot.json")
    raw = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
    if not isinstance(raw, dict):
        raise ValueError("配置根节点必须是 JSON 对象")
    return AppConfig(runtime=parse_runtime(raw), policy=parse_policy(raw), models=parse_models(raw))
