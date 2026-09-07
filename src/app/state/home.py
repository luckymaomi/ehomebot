from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from app.state.account import AccountWorkspace


CONFIG_ROOT = Path(__file__).resolve().parents[3] / "config"


@dataclass(frozen=True, slots=True)
class ApplicationHome:
    root: Path = Path(".ehomebot")

    @property
    def settings_path(self) -> Path:
        return self.root / "settings.toml"

    @property
    def settings_example(self) -> Path:
        return CONFIG_ROOT / "settings.toml.example"

    @property
    def models_path(self) -> Path:
        return self.root / "models.toml"

    @property
    def models_example(self) -> Path:
        return CONFIG_ROOT / "models.toml.example"

    @property
    def allowlist_example(self) -> Path:
        return CONFIG_ROOT / "allowlist.toml.example"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    def initialize_settings(self) -> bool:
        return self._copy_missing(self.settings_example, self.settings_path)

    def initialize_models(self) -> bool:
        return self._copy_missing(self.models_example, self.models_path)

    def initialize_account(self, workspace: AccountWorkspace) -> bool:
        return self._copy_missing(self.allowlist_example, workspace.allowlist_path)

    @staticmethod
    def _copy_missing(example: Path, destination: Path) -> bool:
        if destination.is_file():
            return False
        if not example.is_file():
            raise FileNotFoundError(f"缺少初始化示例：{example}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(example, destination)
        return True
