from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace

from ai.contracts import AgentMessage, ProviderRequest, SystemLayers
from ai.prompt.assembly import block
from ai.models.catalog import ModelDefinition
from core.errors import AIError


@dataclass(frozen=True, slots=True)
class ContextResult:
    request: ProviderRequest
    estimated_tokens: int
    compressed: bool
    earlier_summary: str = ""


class ContextRuntime:
    def __init__(self, *, max_input_tokens: int | None = None, tail_messages: int = 40):
        self.max_input_tokens = max_input_tokens
        self.tail_messages = max(1, int(tail_messages))

    def build(
        self,
        *,
        model: ModelDefinition,
        layers: SystemLayers,
        transcript: tuple[AgentMessage, ...],
        tools: tuple[dict, ...],
    ) -> ContextResult:
        if not transcript or transcript[-1].role not in {"user", "assistant", "tool"}:
            raise AIError("empty_context", "Agent transcript 为空", retryable=False)
        model_budget = model.context_window - model.max_output_tokens
        budget = min(model_budget, self.max_input_tokens or model_budget)
        if budget < 1:
            raise AIError("invalid_context_budget", "模型输入容量配置无效", retryable=False)

        estimated = _request_tokens(layers, transcript, tools)
        if estimated <= budget:
            return ContextResult(
                ProviderRequest(
                    model.model,
                    layers,
                    transcript,
                    tools,
                    model.max_output_tokens,
                ),
                estimated,
                False,
            )

        frames = _conversation_frames(transcript)
        kept: list[tuple[AgentMessage, ...]] = []
        kept_count = 0
        for frame in reversed(frames):
            candidate = [frame, *reversed(kept)]
            flat = tuple(message for group in candidate for message in group)
            if kept and kept_count + len(frame) > self.tail_messages:
                break
            if _request_tokens(layers, flat, tools) > budget and kept:
                break
            kept.insert(0, frame)
            kept_count += len(frame)
        visible = tuple(message for frame in kept for message in frame)
        dropped_count = len(transcript) - len(visible)
        summary = _summarize(
            transcript[:dropped_count],
            max_chars=min(1200, max(24, budget // 5)),
        ) if dropped_count else ""
        if summary:
            layers = replace(
                layers,
                runtime_facts=(*layers.runtime_facts, block(
                    "Earlier conversation summary",
                    summary,
                    purpose="已压缩的较早对话事实，只用于保持当前会话连续性。",
                )),
            )
        estimated = _request_tokens(layers, visible, tools)
        if estimated > budget:
            raise AIError(
                "context_too_large",
                f"当前用户回合需要约 {estimated} tokens，超过输入预算 {budget}",
                retryable=False,
            )
        return ContextResult(
            ProviderRequest(
                model.model,
                layers,
                visible,
                tools,
                model.max_output_tokens,
            ),
            estimated,
            True,
            summary,
        )


def estimate_tokens(value: str) -> int:
    ascii_count = sum(1 for char in value if ord(char) < 128)
    non_ascii_count = len(value) - ascii_count
    return max(1, math.ceil(ascii_count / 4) + non_ascii_count)


def _message_tokens(message: AgentMessage) -> int:
    payload = message.content + message.reasoning_content + message.tool_call_id + message.tool_name
    payload += json.dumps(
        [
            {
                "id": call.call_id,
                "name": call.name,
                "arguments": call.arguments,
                "provider_metadata": dict(call.provider_metadata),
            }
            for call in message.tool_calls
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return 4 + estimate_tokens(payload)


def _request_tokens(
    layers: SystemLayers,
    transcript: tuple[AgentMessage, ...],
    tools: tuple[dict, ...],
) -> int:
    rendered_system = layers.render()
    system_tokens = 4 + estimate_tokens(rendered_system) if rendered_system else 0
    tool_tokens = estimate_tokens(json.dumps(tools, ensure_ascii=False, separators=(",", ":")))
    return system_tokens + tool_tokens + sum(_message_tokens(message) for message in transcript)


def _conversation_frames(messages: tuple[AgentMessage, ...]) -> tuple[tuple[AgentMessage, ...], ...]:
    frames: list[list[AgentMessage]] = []
    for message in messages:
        if message.role == "user" or not frames:
            frames.append([])
        frames[-1].append(message)
    return tuple(tuple(frame) for frame in frames if frame)


def _summarize(messages: tuple[AgentMessage, ...], *, max_chars: int = 1200) -> str:
    lines: list[str] = []
    for message in messages:
        if message.role == "user":
            label = "User"
            value = message.content
        elif message.role == "assistant" and message.tool_calls:
            label = "Assistant tools"
            value = ", ".join(call.name for call in message.tool_calls)
        elif message.role == "tool":
            label = f"Tool {message.tool_name or message.tool_call_id}"
            value = message.content
        else:
            label = "Assistant"
            value = message.content
        normalized = " ".join(value.split())
        if normalized:
            lines.append(f"- {label}: {normalized[:160]}")
    summary = "\n".join(lines)
    if len(summary) <= max_chars:
        return summary
    return summary[: max(1, max_chars - 3)].rstrip() + "..."
