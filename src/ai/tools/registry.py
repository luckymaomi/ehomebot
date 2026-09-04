from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from core.contracts import ConversationKey


@dataclass(frozen=True, slots=True)
class ToolContext:
    """Explicit facts available to one capability invocation."""

    conversation: ConversationKey
    defaults: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]
    execute: Callable[[dict[str, Any], ToolContext], str]

    def as_provider_definition(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    """Registers read and action capabilities behind one stable execution boundary."""

    def __init__(self, tools: tuple[ToolDefinition, ...] = ()):
        self._tools: dict[str, ToolDefinition] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: ToolDefinition) -> None:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool: {tool.name}")
        self._tools[tool.name] = tool

    @property
    def definitions(self) -> tuple[dict[str, Any], ...]:
        return tuple(tool.as_provider_definition() for tool in self._tools.values())

    def execute(self, name: str, arguments: str, *, conversation: ConversationKey, defaults: dict[str, Any] | None = None) -> str:
        try:
            tool = self._tools[name]
        except KeyError as exc:
            raise ValueError(f"unknown tool: {name}") from exc
        try:
            parsed = json.loads(arguments or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid arguments for {name}: {exc.msg}") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"arguments for {name} must be an object")
        return tool.execute(parsed, ToolContext(conversation, dict(defaults or {})))
