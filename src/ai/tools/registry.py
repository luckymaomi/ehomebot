from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from jsonschema import Draft202012Validator, SchemaError

from core.contracts import ConversationKey


@dataclass(frozen=True, slots=True)
class ToolInvocationContext:
    conversation: ConversationKey
    cwd: Path
    defaults: Mapping[str, Any] = field(default_factory=dict)
    timeout_seconds: float = 30.0


@dataclass(frozen=True, slots=True)
class ToolResult:
    content: str
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]
    execute: Callable[[dict[str, Any], ToolInvocationContext], str | ToolResult]
    read_only: bool = False
    timeout_seconds: float = 30.0

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("tool name must not be empty")
        if self.timeout_seconds <= 0:
            raise ValueError(f"tool timeout must be positive: {self.name}")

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
    def __init__(self, tools: tuple[ToolDefinition, ...] = ()):
        self._tools: dict[str, ToolDefinition] = {}
        self._validators: dict[str, Draft202012Validator] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: ToolDefinition) -> None:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool: {tool.name}")
        try:
            Draft202012Validator.check_schema(tool.parameters)
        except SchemaError as exc:
            raise ValueError(f"invalid schema for {tool.name}: {exc.message}") from exc
        self._tools[tool.name] = tool
        self._validators[tool.name] = Draft202012Validator(tool.parameters)

    @property
    def definitions(self) -> tuple[dict[str, Any], ...]:
        return tuple(tool.as_provider_definition() for tool in self._tools.values())

    def is_read_only(self, name: str) -> bool:
        return self._definition(name).read_only

    def execute(
        self,
        name: str,
        arguments: str,
        *,
        conversation: ConversationKey,
        defaults: Mapping[str, Any] | None = None,
    ) -> ToolResult:
        tool = self._definition(name)
        try:
            parsed = json.loads(arguments or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid arguments for {name}: {exc.msg}") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"arguments for {name} must be an object")
        errors = sorted(self._validators[name].iter_errors(parsed), key=lambda item: list(item.path))
        if errors:
            location = ".".join(str(part) for part in errors[0].path)
            prefix = f" at {location}" if location else ""
            raise ValueError(f"invalid arguments for {name}{prefix}: {errors[0].message}")
        values = dict(defaults or {})
        cwd = Path(values.pop("cwd", Path.cwd())).resolve()
        context = ToolInvocationContext(
            conversation,
            cwd,
            values,
            timeout_seconds=tool.timeout_seconds,
        )
        result = tool.execute(parsed, context)
        if isinstance(result, ToolResult):
            return result
        return ToolResult(str(result))

    def _definition(self, name: str) -> ToolDefinition:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ValueError(f"unknown tool: {name}") from exc
