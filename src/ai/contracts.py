from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Mapping, Protocol

from ai.prompt.assembly import PromptAssembly, PromptBlock


AgentRole = Literal["user", "assistant", "tool"]


@dataclass(frozen=True, slots=True)
class ToolCall:
    call_id: str
    name: str
    arguments: str
    provider_metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.call_id.strip():
            raise ValueError("tool call id must not be empty")
        if not self.name.strip():
            raise ValueError("tool name must not be empty")


@dataclass(frozen=True, slots=True)
class AgentMessage:
    role: AgentRole
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str = ""
    tool_name: str = ""
    reasoning_content: str = ""
    provider_metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.role not in {"user", "assistant", "tool"}:
            raise ValueError(f"unsupported agent role: {self.role}")
        if self.role == "user" and (self.tool_calls or self.tool_call_id):
            raise ValueError("user message cannot carry tool protocol fields")
        if self.role == "assistant" and not self.content.strip() and not self.tool_calls:
            raise ValueError("assistant message must contain text or tool calls")
        if self.role == "tool" and not self.tool_call_id.strip():
            raise ValueError("tool message must identify its tool call")


@dataclass(frozen=True, slots=True)
class SystemLayers:
    static_rules: tuple[PromptBlock, ...] = ()
    persona: tuple[PromptBlock, ...] = ()
    runtime_facts: tuple[PromptBlock, ...] = ()
    skill_index: tuple[PromptBlock, ...] = ()

    @property
    def assembly(self) -> PromptAssembly:
        return PromptAssembly(
            static=self.static_rules,
            persona=self.persona,
            runtime=self.runtime_facts,
            skills=self.skill_index,
        )

    def messages(self) -> tuple[str, ...]:
        return self.assembly.messages()


@dataclass(frozen=True, slots=True)
class ProviderRequest:
    model: str
    system_layers: SystemLayers
    messages: tuple[AgentMessage, ...]
    tools: tuple[dict[str, Any], ...]
    max_output_tokens: int
    tool_choice: Literal["auto"] = "auto"


@dataclass(frozen=True, slots=True)
class ProviderResponse:
    content: str
    model: str = ""
    provider: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    reasoning_content: str = ""
    provider_metadata: Mapping[str, Any] = field(default_factory=dict)
    usage: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AgentResult:
    text: str
    model: str
    provider: str
    tool_messages: tuple[AgentMessage, ...] = ()
    usage: Mapping[str, int] = field(default_factory=dict)


class ProviderAdapter(Protocol):
    name: str

    def complete(self, request: ProviderRequest, *, timeout: float | None = None) -> ProviderResponse: ...

    def health_check(self, *, timeout: float | None = None) -> None: ...
