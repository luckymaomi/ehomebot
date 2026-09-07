from __future__ import annotations

from dataclasses import dataclass

from ai.contracts import ProviderAdapter


@dataclass
class ProviderRegistry:
    providers: dict[str, ProviderAdapter]
    active_model: str

    def register(self, model_id: str, provider: ProviderAdapter) -> None:
        self.providers[model_id] = provider

    def select(self, model_id: str | None = None) -> ProviderAdapter:
        selected = model_id or self.active_model
        try:
            return self.providers[selected]
        except KeyError as exc:
            raise ValueError(f"未注册 AI 模型: {selected}") from exc

    def switch(self, model_id: str) -> None:
        self.select(model_id)
        self.active_model = model_id
