from __future__ import annotations

from typing import Any

from ai.models.catalog import ModelCatalog, ModelDefinition
from ai.prompt.config import PromptConfig


def default_models() -> dict[str, ModelDefinition]:
    return {
        "siliconflow": ModelDefinition("siliconflow", "siliconflow", "deepseek-ai/DeepSeek-V3", "https://api.siliconflow.cn/v1/chat/completions"),
        "zhipu": ModelDefinition("zhipu", "zhipu", "glm-4-flash", "https://open.bigmodel.cn/api/paas/v4/chat/completions"),
        "deepseek": ModelDefinition("deepseek", "deepseek", "deepseek-chat", "https://api.deepseek.com/chat/completions"),
        "xfai": ModelDefinition("xfai", "xfai", "Spark LITE", "https://api.pearapi.ai/api/xfai/"),
    }


def parse_models(raw: dict[str, Any], *, prompt_raw: dict[str, Any] | None = None) -> ModelCatalog:
    definitions = default_models()
    model_definitions = raw.get("definitions") or {}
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
    active_model = str(raw.get("active_model", "xfai"))
    if active_model not in definitions:
        raise ValueError(f"未配置 active_model: {active_model}")
    prompt_raw = prompt_raw or {}
    prompts = PromptConfig(
        system=str(prompt_raw.get("system", PromptConfig().system)),
        personality=str(prompt_raw.get("personality", PromptConfig().personality)),
        skill_policy=str(prompt_raw.get("skill_policy", PromptConfig().skill_policy)),
    )
    return ModelCatalog(definitions=definitions, active_model=active_model, prompt=prompts)
