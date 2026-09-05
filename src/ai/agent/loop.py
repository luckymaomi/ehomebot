from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Callable

from core.contracts import AIRequest, AIResponse, ConversationKey, ToolExchange, ToolTrace
from core.errors import AIError
from ai.tools.registry import ToolRegistry


@dataclass(frozen=True, slots=True)
class AgentTurn:
    """Immutable identity for one bounded model/tool turn."""

    turn_id: str
    conversation: ConversationKey
    purpose: str


@dataclass(frozen=True, slots=True)
class AgentLoopResult:
    response: AIResponse
    turn: AgentTurn
    rounds: int


class AgentLoop:
    """Runs provider requests and explicit tool batches until a final answer."""

    def __init__(self, *, tool_registry: ToolRegistry | None = None, max_rounds: int = 3,
                 turn_id_factory: Callable[[], str] | None = None):
        self.tool_registry = tool_registry
        self.max_rounds = max(0, int(max_rounds))
        self._turn_id_factory = turn_id_factory

    def run(self, provider, request: AIRequest, *, timeout: float | None = None,
            tool_defaults: dict[str, object] | None = None, cancel_event=None) -> AgentLoopResult:
        import uuid

        turn = AgentTurn(
            self._turn_id_factory() if self._turn_id_factory else uuid.uuid4().hex,
            request.conversation,
            request.purpose,
        )
        registry = self.tool_registry
        exchanges: list[ToolExchange] = []
        traces: list[ToolTrace] = []
        current = request
        for round_index in range(self.max_rounds + 1):
            _raise_if_cancelled(cancel_event)
            response = provider.generate(current, timeout=timeout)
            _raise_if_cancelled(cancel_event)
            if not response.tool_calls:
                return AgentLoopResult(
                    replace(response, tool_trace=tuple(traces)),
                    turn,
                    round_index + 1,
                )
            if registry is None:
                raise AIError("tool_unavailable", "模型请求了未注册的工具", retryable=False)
            batch: list[ToolTrace] = []
            for call in response.tool_calls:
                _raise_if_cancelled(cancel_event)
                try:
                    output = registry.execute(
                        call.name,
                        call.arguments,
                        conversation=request.conversation,
                        defaults=tool_defaults,
                    )
                    trace = ToolTrace(call.call_id, call.name, call.arguments, output, True)
                except Exception as exc:
                    output = json.dumps(
                        {"ok": False, "error": str(exc), "tool": call.name},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    trace = ToolTrace(call.call_id, call.name, call.arguments, output, False)
                batch.append(trace)
                traces.append(trace)
                _raise_if_cancelled(cancel_event)
            exchanges.append(ToolExchange(tuple(response.tool_calls), tuple(batch), response.text))
            current = replace(request, tool_replay=tuple(exchanges))
        raise AIError("tool_round_limit", "工具调用轮次超过限制", retryable=False)


def _raise_if_cancelled(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise AIError("cancelled", "当前回复已停止", retryable=False)
