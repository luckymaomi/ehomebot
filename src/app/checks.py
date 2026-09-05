from __future__ import annotations

from pathlib import Path

from app.application import build_application
from app.config.loader import load_config
from app.state.home import ApplicationHome


def run_check(settings_path: Path | None, home_path: Path) -> int:
    try:
        home = ApplicationHome(home_path)
        home.initialize_settings()
        home.initialize_models()
        config = load_config(settings_path, home=home.root)
        if config.context_limit < 1 or config.max_reply_chars < 100:
            raise ValueError("上下文或回复长度配置无效")
        application = build_application(config)
        application.close()
    except Exception as exc:
        print(f"南航 E 家机器人自检失败：{exc}")
        return 1
    print("南航 E 家机器人自检通过。")
    return 0
