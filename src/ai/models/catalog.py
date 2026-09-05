from __future__ import annotations

from dataclasses import dataclass, field

from ai.prompt.builder import PromptConfig


@dataclass(frozen=True, slots=True)
class ModelDefinition:
    model_id: str
    provider: str
    model: str
    endpoint: str
    api_key: str = ""
    timeout: float = 45.0
    context_window: int = 128000
    max_output_tokens: int = 8192


@dataclass(frozen=True, slots=True)
class ModelCatalog:
    definitions: dict[str, ModelDefinition] = field(default_factory=dict)
    active_model: str = "siliconflow"
    prompt: PromptConfig = field(default_factory=PromptConfig)

    def get(self, model_id: str | None = None) -> ModelDefinition:
        selected = model_id or self.active_model
        try:
            return self.definitions[selected]
        except KeyError as exc:
            raise ValueError(f"未配置 AI 模型: {selected}") from exc
