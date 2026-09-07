from __future__ import annotations

import uuid
from pathlib import Path

from ai.agent.loop import AgentRuntime
from ai.context.runtime import ContextRuntime
from ai.context.transcript import TranscriptStore
from ai.contracts import AgentResult, SystemLayers
from ai.models.catalog import ModelCatalog
from ai.providers.deepseek import DeepSeekProvider
from ai.providers.registry import ProviderRegistry
from ai.providers.siliconflow import SiliconFlowProvider
from ai.providers.zhipu import ZhipuProvider
from ai.skills.catalog import SkillCatalog
from ai.tools.registry import ToolRegistry
from ai.transports.openai_compatible import OpenAICompatibleAdapter
from core.contracts import CanonicalMessage, ConversationKey, RuntimeEventSink
from core.errors import AIError, UnsupportedAttachmentError


class AIService:
    def __init__(
        self,
        catalog: ModelCatalog,
        providers=None,
        *,
        transcript: TranscriptStore | None = None,
        database_path: str | Path = ":memory:",
        tools: ToolRegistry | None = None,
        skills: SkillCatalog | None = None,
        max_input_tokens: int | None = None,
        context_tail_messages: int = 40,
        turn_timeout_seconds: float = 300.0,
    ):
        self.catalog = catalog
        self.skills = skills or SkillCatalog.discover()
        provider_types = {
            "zhipu": ZhipuProvider,
            "siliconflow": SiliconFlowProvider,
            "deepseek": DeepSeekProvider,
        }
        registered = providers or {
            model_id: provider_types.get(definition.provider, OpenAICompatibleAdapter)(definition)
            for model_id, definition in catalog.definitions.items()
        }
        self.registry = ProviderRegistry(registered, catalog.active_model)
        self.tools = tools or ToolRegistry()
        self.transcript = transcript or TranscriptStore(database_path)
        self.agent = AgentRuntime(
            self.transcript,
            ContextRuntime(
                max_input_tokens=max_input_tokens,
                tail_messages=context_tail_messages,
            ),
            turn_timeout_seconds=turn_timeout_seconds,
        )

    @property
    def active_model(self) -> str:
        return self.registry.active_model

    def register(self, model_id: str, provider) -> None:
        self.registry.register(model_id, provider)

    def switch(self, model_id: str) -> None:
        self.registry.switch(model_id)

    def health_check(self, *, model: str | None = None) -> None:
        selected = model or self.active_model
        provider = self.registry.select(selected)
        definition = self.catalog.get(selected)
        provider.health_check(timeout=definition.timeout)

    def generate(
        self,
        message: CanonicalMessage,
        *,
        runtime_facts: tuple[str, ...] = (),
        tools: ToolRegistry | None = None,
        tool_defaults: dict[str, object] | None = None,
        cancel_event=None,
        event_sink: RuntimeEventSink | None = None,
        turn_id: str | None = None,
        model: str | None = None,
        include_skill_index: bool = True,
    ) -> AgentResult:
        for attachment in message.attachments:
            if attachment.kind not in {"image", "file"}:
                raise UnsupportedAttachmentError(f"不支持附件类型：{attachment.kind}")
        selected = model or self.active_model
        definition = self.catalog.get(selected)
        provider = self.registry.select(selected)
        registry = tools or self.tools
        skill_lines = (
            tuple(f"{item['name']}: {item['description']}" for item in self.skills.index())
            if include_skill_index
            else ()
        )
        layers = SystemLayers(
            static_rules=(self.catalog.prompt.system,),
            persona=(self.catalog.prompt.personality,),
            runtime_facts=runtime_facts,
            skill_index=skill_lines,
        )
        try:
            return self.agent.run(
                provider=provider,
                model=definition,
                conversation=message.conversation,
                user_text=message.text,
                layers=layers,
                tools=registry.definitions,
                tool_registry=registry,
                tool_defaults=tool_defaults,
                cancel_event=cancel_event,
                event_sink=event_sink,
                turn_id=turn_id or uuid.uuid4().hex,
                message_id=message.message_id,
            )
        except (AIError, UnsupportedAttachmentError):
            raise
        except Exception as exc:
            raise AIError("provider_failed", f"AI Provider 执行失败：{exc}", retryable=True) from exc

    def clear(self, conversation: ConversationKey) -> None:
        self.transcript.clear(conversation)

    def close(self) -> None:
        self.transcript.close()
