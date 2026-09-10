from __future__ import annotations

import uuid
import json
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from ai.agent.loop import AgentRuntime
from ai.context.runtime import ContextRuntime, estimate_tokens
from ai.context.transcript import TranscriptStore
from ai.contracts import AgentMessage, AgentResult, ProviderRequest, SystemLayers
from ai.models.catalog import ModelCatalog
from ai.prompt.builder import build_agent_prompt, build_direct_chat_prompt, build_summary_prompt
from ai.providers.deepseek import DeepSeekProvider
from ai.providers.registry import ProviderRegistry
from ai.providers.siliconflow import SiliconFlowProvider
from ai.providers.zhipu import ZhipuProvider
from ai.providers.xfai import XfaiProvider
from ai.skills.catalog import SkillCatalog
from ai.tools.registry import ToolRegistry
from ai.transports.openai_compatible import OpenAICompatibleAdapter
from core.contracts import CanonicalMessage, ConversationKey, RuntimeEvent, RuntimeEventSink
from core.errors import AIError, UnsupportedAttachmentError, user_facing_ai_error


@dataclass(frozen=True, slots=True)
class HistorySummarySection:
    position: int
    total: int
    record_count: int
    text: str


class AIService:
    _DIRECT_CHAT_PREVIOUS_TURNS = 2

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
        execution_mode: str = "agent",
    ):
        self.execution_mode = _execution_mode(execution_mode)
        self.catalog = catalog
        self.skills = skills or SkillCatalog.discover()
        provider_types = {
            "zhipu": ZhipuProvider,
            "siliconflow": SiliconFlowProvider,
            "deepseek": DeepSeekProvider,
            "xfai": XfaiProvider,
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
        if self.execution_mode == "direct_chat":
            return self._direct_chat(
                provider=provider,
                definition=definition,
                message=message,
                cancel_event=cancel_event,
                event_sink=event_sink,
                turn_id=turn_id or uuid.uuid4().hex,
            )
        registry = tools or self.tools
        assembly = build_agent_prompt(
            system=self.catalog.prompt.system,
            skill_policy=self.catalog.prompt.skill_policy,
            personality=self.catalog.prompt.personality,
            runtime_facts=runtime_facts,
            skills=self.skills.index() if include_skill_index else (),
        )
        layers = SystemLayers(
            static_rules=assembly.static,
            persona=assembly.persona,
            runtime_facts=assembly.runtime,
            skill_index=assembly.skills,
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

    def _direct_chat(
        self,
        *,
        provider,
        definition,
        message: CanonicalMessage,
        cancel_event,
        event_sink: RuntimeEventSink | None,
        turn_id: str,
    ) -> AgentResult:
        user_text = message.text.strip()
        if not user_text:
            raise AIError("empty_user_message", "用户消息为空", retryable=False)
        _raise_if_cancelled(cancel_event)
        previous = self._direct_chat_history(message.conversation)
        user_message = AgentMessage("user", user_text)
        assembly = build_direct_chat_prompt(
            system=self.catalog.prompt.system,
            personality=self.catalog.prompt.personality,
        )
        request = ProviderRequest(
            definition.model,
            SystemLayers(static_rules=assembly.static, persona=assembly.persona),
            (*previous, user_message),
            (),
            definition.max_output_tokens,
        )
        self.transcript.append(message.conversation, user_message)
        wait_started_at = time.monotonic()
        _publish(
            event_sink,
            RuntimeEvent(
                "model_wait_started",
                conversation=message.conversation,
                message_id=message.message_id,
                turn_id=turn_id,
                state="running",
            ),
        )
        try:
            response = provider.complete(request, timeout=definition.timeout)
        except Exception as exc:
            _publish(
                event_sink,
                RuntimeEvent(
                    "model_wait_finished",
                    conversation=message.conversation,
                    message_id=message.message_id,
                    turn_id=turn_id,
                    state="failed",
                    ok=False,
                    detail=user_facing_ai_error(exc) if isinstance(exc, AIError) else "AI服务暂时不可用",
                    data={"elapsed_seconds": time.monotonic() - wait_started_at},
                ),
            )
            raise
        _publish(
            event_sink,
            RuntimeEvent(
                "model_wait_finished",
                conversation=message.conversation,
                message_id=message.message_id,
                turn_id=turn_id,
                state="completed",
                ok=True,
                data={"elapsed_seconds": time.monotonic() - wait_started_at},
            ),
        )
        _raise_if_cancelled(cancel_event)
        if response.tool_calls:
            raise AIError("direct_chat_tool_calls", "直接聊天模式不支持工具调用", retryable=False)
        assistant = AgentMessage("assistant", response.content.strip())
        self.transcript.append(message.conversation, assistant)
        return AgentResult(
            assistant.content,
            response.model or definition.model,
            response.provider or provider.name,
            usage=response.usage,
        )

    def _direct_chat_history(self, conversation: ConversationKey) -> tuple[AgentMessage, ...]:
        completed_turns: list[tuple[AgentMessage, AgentMessage]] = []
        pending_user: AgentMessage | None = None
        for item in self.transcript.load(conversation):
            if item.role == "user":
                pending_user = item
            elif item.role == "assistant" and pending_user is not None and not item.tool_calls:
                completed_turns.append((pending_user, item))
                pending_user = None
        return tuple(
            message
            for turn in completed_turns[-self._DIRECT_CHAT_PREVIOUS_TURNS:]
            for message in turn
        )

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
    ) -> Iterator[HistorySummarySection]:
        """Yield independent summaries without mutating the live conversation transcript."""
        selected = self.active_model
        definition = self.catalog.get(selected)
        provider = self.registry.select(selected)
        rows = tuple(
            record.as_dict() if hasattr(record, "as_dict") else dict(record)
            for record in records
        )
        chunks = self._history_chunks(definition, argument, rows)
        for index, chunk in enumerate(chunks, 1):
            prompt = self._history_prompt(argument, chunk)
            yield HistorySummarySection(
                index,
                len(chunks),
                len(chunk),
                self._summary_call(
                    provider,
                    definition,
                    message,
                    prompt,
                    cancel_event,
                    event_sink,
                    f"{turn_id}:history-{index}",
                ),
            )

    def _history_chunks(self, definition, argument: str, rows: tuple[dict, ...]) -> tuple[tuple[dict, ...], ...]:
        if self._summary_fits(definition, self._history_prompt(argument, rows)):
            return (rows,)
        if not rows:
            return (rows,)

        empty_context = self._summary_context(definition, self._history_prompt(argument, ()))
        budget = min(
            definition.context_window - definition.max_output_tokens,
            self.agent.context.max_input_tokens or definition.context_window - definition.max_output_tokens,
        )
        remaining = budget - empty_context.estimated_tokens - 8
        if remaining < 1:
            raise AIError("history_context_too_large", "历史总结提示词超过当前模型输入容量", retryable=False)

        candidates: list[tuple[dict, ...]] = []
        current: list[dict] = []
        used = 0
        for row in rows:
            encoded = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            cost = estimate_tokens(encoded) + 2
            if current and used + cost > remaining:
                candidates.append(tuple(current))
                current, used = [], 0
            current.append(row)
            used += cost
        if current:
            candidates.append(tuple(current))

        chunks: list[tuple[dict, ...]] = []
        for candidate in candidates:
            chunks.extend(self._fit_history_chunk(definition, argument, candidate))
        return tuple(chunks)

    def _fit_history_chunk(self, definition, argument: str, rows: tuple[dict, ...]) -> tuple[tuple[dict, ...], ...]:
        if self._summary_fits(definition, self._history_prompt(argument, rows)):
            return (rows,)
        if len(rows) == 1:
            raise AIError("history_record_too_large", "单条历史记录超过当前模型输入容量", retryable=False)
        midpoint = len(rows) // 2
        return (
            *self._fit_history_chunk(definition, argument, rows[:midpoint]),
            *self._fit_history_chunk(definition, argument, rows[midpoint:]),
        )

    def _summary_fits(self, definition, prompt: str) -> bool:
        try:
            return not self._summary_context(definition, prompt).compressed
        except AIError as exc:
            if exc.code == "context_too_large":
                return False
            raise

    def _summary_context(self, definition, prompt: str):
        return ContextRuntime(
            max_input_tokens=self.agent.context.max_input_tokens,
            tail_messages=1,
        ).build(
            model=definition,
            layers=self._summary_layers(),
            transcript=(AgentMessage("user", prompt),),
            tools=(),
        )

    @staticmethod
    def _history_prompt(argument: str, rows: tuple[dict, ...]) -> str:
        evidence = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
        return (
            f"请直接回答用户的“总结 {argument}”请求。只依据以下按时间顺序排列的 E 家历史记录，"
            "输出详细、具体、连贯的纯文本总结；保留关键人物、时间、事件、决定、原因、结果和待办；"
            "不要猜测，不要使用 Markdown，不要解释总结方法。\n"
            f"历史记录（JSON）：{evidence}"
        )

    def _summary_call(self, provider, definition, message, prompt, cancel_event, event_sink, turn_id: str) -> str:
        temporary = TranscriptStore(":memory:")
        runtime = AgentRuntime(
            temporary,
            ContextRuntime(max_input_tokens=self.agent.context.max_input_tokens, tail_messages=2),
            turn_timeout_seconds=self.agent.turn_timeout_seconds,
        )
        try:
            layers = self._summary_layers()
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

    def _summary_layers(self) -> SystemLayers:
        assembly = build_summary_prompt(
            system=self.catalog.prompt.system,
            personality=self.catalog.prompt.personality,
            runtime_fact="这是历史总结专用回合；只依据提供的历史证据，不调用工具或 Skill。",
        )
        return SystemLayers(
            static_rules=assembly.static,
            persona=assembly.persona,
            runtime_facts=assembly.runtime,
            skill_index=assembly.skills,
        )

    def close(self) -> None:
        self.transcript.close()


def _raise_if_cancelled(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise AIError("cancelled", "当前回复已停止", retryable=False)


def _execution_mode(value: str) -> str:
    mode = str(value or "").strip()
    if mode not in {"agent", "direct_chat"}:
        raise ValueError("ai.execution_mode 只能是 agent 或 direct_chat")
    return mode


def _publish(event_sink: RuntimeEventSink | None, event: RuntimeEvent) -> None:
    if event_sink is None:
        return
    try:
        event_sink.publish(event)
    except Exception:
        pass
