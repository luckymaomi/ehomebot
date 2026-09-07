from __future__ import annotations

import uuid
from pathlib import Path

from ai.agent.loop import AgentRuntime
from ai.context.runtime import ContextRuntime, estimate_tokens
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

    def summarize_history(
        self,
        message: CanonicalMessage,
        records,
        *,
        argument: str,
        cancel_event=None,
        event_sink: RuntimeEventSink | None = None,
        turn_id: str = "",
    ) -> str:
        """Summarize a complete history stream without mutating the live transcript."""
        selected = self.active_model
        definition = self.catalog.get(selected)
        provider = self.registry.select(selected)
        budget = min(
            definition.context_window - definition.max_output_tokens,
            self.agent.context.max_input_tokens or definition.context_window - definition.max_output_tokens,
        )
        chunk_budget = max(1, budget // 3)
        chunks: list[list[dict]] = []
        current: list[dict] = []
        used = 0
        for record in records:
            row = record.as_dict() if hasattr(record, "as_dict") else dict(record)
            cost = estimate_tokens(str(row)) + 12
            if current and used + cost > chunk_budget:
                chunks.append(current)
                current, used = [], 0
            current.append(row)
            used += cost
        if current:
            chunks.append(current)
        if not chunks:
            chunks = [[]]

        working = ""
        for index, chunk in enumerate(chunks, 1):
            prompt = (
                "请整理以下按时间顺序排列的 E 家历史消息，形成可继续合并的事实摘要。"
                "保留人物、时间、事件、决定、原因、结果和待办；不要猜测，不要使用 Markdown。\n"
                f"这是第 {index}/{len(chunks)} 段。\n"
                f"已有摘要：{working[-8000:] or '无'}\n"
                f"本段记录：{chunk or '无可用历史记录'}"
            )
            working = self._summary_call(
                provider, definition, message, prompt, cancel_event, event_sink, f"{turn_id}:history-{index}"
            )
        final_prompt = (
            f"请根据下面的完整历史工作摘要，直接回答用户的“总结 {argument}”请求。"
            "输出一个详细、具体、连贯的纯文本总结；保留关键人物、时间、事件、决定、原因、结果和待办，"
            "不要输出 Markdown、标题、列表或解释你如何总结。\n工作摘要：" + working
        )
        return self._summary_call(provider, definition, message, final_prompt, cancel_event, event_sink, f"{turn_id}:history-final")

    def _summary_call(self, provider, definition, message, prompt, cancel_event, event_sink, turn_id: str) -> str:
        temporary = TranscriptStore(":memory:")
        runtime = AgentRuntime(
            temporary,
            ContextRuntime(max_input_tokens=self.agent.context.max_input_tokens, tail_messages=2),
            turn_timeout_seconds=self.agent.turn_timeout_seconds,
        )
        try:
            layers = SystemLayers(
                static_rules=(self.catalog.prompt.system,),
                persona=(self.catalog.prompt.personality,),
                runtime_facts=("这是历史总结专用回合；只依据提供的历史证据，不调用工具或 Skill。",),
            )
            result = runtime.run(
                provider=provider,
                model=definition,
                conversation=message.conversation,
                user_text=prompt,
                layers=layers,
                tools=(),
                tool_registry=ToolRegistry(),
                cancel_event=cancel_event,
                event_sink=event_sink,
                turn_id=turn_id,
                message_id=message.message_id,
            )
            return result.text.strip()
        finally:
            temporary.close()

    def close(self) -> None:
        self.transcript.close()
