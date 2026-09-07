from __future__ import annotations

import json

from ai.skills.catalog import SkillCatalog
from ai.tools.registry import ToolDefinition, ToolInvocationContext, ToolResult


def definition(catalog: SkillCatalog) -> ToolDefinition:
    return ToolDefinition(
        "skill_load",
        "按名称加载一项 Skill 的工作说明。Skill 引用的资源继续使用通用 read 工具读取。",
        {
            "type": "object",
            "properties": {"name": {"type": "string", "minLength": 1}},
            "required": ["name"],
            "additionalProperties": False,
        },
        lambda arguments, context: _load(catalog, arguments, context),
        read_only=True,
        timeout_seconds=10.0,
    )


def _load(catalog: SkillCatalog, arguments: dict, _context: ToolInvocationContext) -> ToolResult:
    name = str(arguments["name"]).strip()
    return ToolResult(json.dumps(
        {"name": name, "content": catalog.load(name)},
        ensure_ascii=False,
        separators=(",", ":"),
    ))
