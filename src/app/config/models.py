from __future__ import annotations

from typing import Any

from ai.models.catalog import ModelCatalog, ModelDefinition
from ai.prompt.builder import PromptConfig


def default_models() -> dict[str, ModelDefinition]:
    return {
        "zhipu-glm": ModelDefinition("zhipu-glm", "zhipu", "glm-4-flash", "https://open.bigmodel.cn/api/paas/v4/chat/completions"),
        "siliconflow-deepseek": ModelDefinition("siliconflow-deepseek", "siliconflow", "deepseek-ai/DeepSeek-V3", "https://api.siliconflow.cn/v1/chat/completions"),
        "deepseek-v4-flash": ModelDefinition("deepseek-v4-flash", "deepseek", "deepseek-v4-flash", "https://api.deepseek.com/chat/completions"),
        "deepseek-v4-pro": ModelDefinition("deepseek-v4-pro", "deepseek", "deepseek-v4-pro", "https://api.deepseek.com/chat/completions"),
        "deepseek-v4-flash-vision-exp": ModelDefinition("deepseek-v4-flash-vision-exp", "deepseek", "deepseek-v4-flash-vision-exp", "https://api.deepseek.com/chat/completions"),
    }


def parse_models(raw: dict[str, Any]) -> ModelCatalog:
    definitions = default_models()
    models_raw = raw.get("models") or {}
    model_definitions = models_raw.get("definitions") or {}
    for model_name, item in model_definitions.items():
        if not isinstance(item, dict):
            continue
        base = definitions.get(model_name, ModelDefinition(str(model_name), str(item.get("name", model_name)), str(item.get("model", model_name)), str(item.get("endpoint", ""))))
        definitions[str(model_name)] = ModelDefinition(
            model_id=str(model_name),
            provider=str(item.get("provider", item.get("name", base.provider))),
            model=str(item.get("model", base.model)),
            endpoint=str(item.get("endpoint", base.endpoint)),
            api_key=str(item.get("api_key", base.api_key)),
            timeout=float(item.get("timeout", base.timeout)),
            context_window=max(256, int(item.get("context_window", base.context_window))),
            max_output_tokens=max(1, int(item.get("max_output_tokens", base.max_output_tokens))),
        )
    active_model = str(models_raw.get("active_model", "siliconflow-deepseek"))
    if active_model not in definitions:
        raise ValueError(f"未配置 active_model: {active_model}")
    prompt_raw = raw.get("prompt") or {}
    prompts = PromptConfig(
        system=str(prompt_raw.get("system", PromptConfig().system)),
        summary=str(prompt_raw.get("summary", PromptConfig().summary)),
        work=str(prompt_raw.get("work", PromptConfig().work)),
    )
    return ModelCatalog(definitions=definitions, active_model=active_model, prompt=prompts)
