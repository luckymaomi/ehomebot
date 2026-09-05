from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from app.state.account import AccountWorkspace


@dataclass(frozen=True, slots=True)
class ApplicationHome:
    root: Path = Path(".ehomebot")

    @property
    def settings_path(self) -> Path:
        return self.root / "settings.json"

    @property
    def settings_template(self) -> Path:
        return self.root / "templates" / "settings.json"

    @property
    def allowlist_template(self) -> Path:
        return self.root / "templates" / "allowlist.json"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    def initialize_settings(self) -> bool:
        return self._copy_missing(self.settings_template, self.settings_path)

    def initialize_account(self, workspace: AccountWorkspace) -> bool:
        return self._copy_missing(self.allowlist_template, workspace.allowlist_path)

    @staticmethod
    def _copy_missing(template: Path, destination: Path) -> bool:
        if destination.is_file():
            return False
        if not template.is_file():
            raise FileNotFoundError(f"缺少初始化模板：{template}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(template, destination)
        return True
