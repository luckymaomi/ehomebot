from __future__ import annotations

import json

from ai.skills.catalog import SkillCatalog
from ai.tools.registry import ToolDefinition, ToolInvocationContext, ToolResult


def definition(catalog: SkillCatalog) -> ToolDefinition:
    return ToolDefinition(
        "skill_load",
        "按名称加载一项 Skill 的完整工作说明。只要当前问题命中该 Skill 的适用范围，必须先调用本工具；"
        "Skill 引用的资源继续使用通用 read 工具读取。",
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
    skill = catalog.get(name)
    return ToolResult(json.dumps(
        {
            "ok": True,
            "skill": {
                "name": skill.name,
                "description": skill.description,
                "path": str(skill.path) if skill.path else "",
            },
            "content": catalog.load(name),
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ))
