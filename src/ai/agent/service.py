from __future__ import annotations

from dataclasses import replace

from core.contracts import AIRequest, AIResponse, RuntimeEventSink
from core.errors import AIError, UnsupportedAttachmentError
from ai.agent.loop import AgentLoop
from ai.models.catalog import ModelCatalog
from ai.prompt.builder import PromptBuilder
from ai.providers.deepseek import DeepSeekProvider
from ai.providers.registry import ProviderRegistry
from ai.providers.siliconflow import SiliconFlowProvider
from ai.providers.zhipu import ZhipuProvider
from ai.skills.catalog import SkillCatalog
from ai.tools.registry import ToolRegistry
from ai.transports.openai_compatible import OpenAICompatibleTransport


class AIService:
    """Selects a model and delegates one request to the Agent Loop."""

    def __init__(self, catalog: ModelCatalog, providers=None, *, prompts: PromptBuilder | None = None,
                 tools: ToolRegistry | None = None, skills: SkillCatalog | None = None,
                 max_tool_rounds: int = 3):
        self.catalog = catalog
        self.prompts = prompts or PromptBuilder(catalog.prompt)
        self.skills = skills or SkillCatalog()
        provider_types = {"zhipu": ZhipuProvider, "siliconflow": SiliconFlowProvider, "deepseek": DeepSeekProvider}
        registered = providers or {
            model_id: provider_types.get(definition.provider, OpenAICompatibleTransport)(definition, self.prompts)
            for model_id, definition in catalog.definitions.items()
        }
        self.registry = ProviderRegistry(registered, catalog.active_model)
        self.tools = tools
        self.max_tool_rounds = max(0, int(max_tool_rounds))

    @property
    def active_model(self) -> str:
        return self.registry.active_model

    def register(self, model_id: str, provider) -> None:
        self.registry.register(model_id, provider)

    def switch(self, model_id: str) -> None:
        self.registry.switch(model_id)

    def health_check(self, *, model: str | None = None) -> None:
        """Validate the active provider before the Runtime accepts messages."""
        selected = model or self.active_model
        provider = self.registry.select(selected)
        check = getattr(provider, "health_check", None)
        if check is None:
            raise AIError("provider_health_unsupported", f"Provider {selected} 不支持启动健康检查")
        definition = self.catalog.definitions.get(selected)
        check(timeout=definition.timeout if definition else None)

    def generate(self, request: AIRequest, *, model: str | None = None,
                 tools: ToolRegistry | None = None, tool_defaults: dict[str, object] | None = None,
                 max_tool_rounds: int | None = None, cancel_event=None,
                 event_sink: RuntimeEventSink | None = None,
                 turn_id: str | None = None) -> AIResponse:
        for attachment in request.attachments:
            if attachment.kind not in {"image", "file"}:
                raise UnsupportedAttachmentError(f"不支持附件类型：{attachment.kind}")
        selected = model or request.model or self.active_model
        provider = self.registry.select(selected)
        definition = self.catalog.definitions.get(selected)
        timeout = definition.timeout if definition else None
        registry = tools or self.tools
        current = replace(
            request,
            model=selected,
            tools=registry.definitions if registry else (),
            skill_index=request.skill_index or self.skills.index(),
        )
        loop = AgentLoop(
            tool_registry=registry,
            max_rounds=self.max_tool_rounds if max_tool_rounds is None else max_tool_rounds,
        )
        try:
            return loop.run(
                provider,
                current,
                timeout=timeout,
                tool_defaults=tool_defaults,
                cancel_event=cancel_event,
                event_sink=event_sink,
                turn_id=turn_id,
            ).response
        except (AIError, UnsupportedAttachmentError):
            raise
        except Exception as exc:
            raise AIError("provider_failed", "AI Provider 执行失败", retryable=True) from exc


__all__ = ["AIService"]
