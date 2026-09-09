from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from .contracts import UniversalQueryResult


def format_result(command_kind: str, result: UniversalQueryResult) -> str:
    data = result.result
    if command_kind == "caac_count":
        summary = data.get("summary")
        summary = summary if isinstance(summary, dict) else {}
        total = summary.get("total", summary.get("recordCount", 0))
        return f"CAAC 当前注册人员总数：{total} 人"
    tables = data.get("tables")
    tables = tables if isinstance(tables, list) else []
    title = {
        "flight_stats": "飞行经历查询结果",
        "background": "人员背景查询结果",
        "qualification": "资质查询结果",
        "lock_submit": "锁班提交结果",
    }.get(command_kind, "万能查询结果")
    sections = [title]
    for table in tables:
        if not isinstance(table, dict):
            continue
        sections.append(_format_table(table))
    if len(sections) == 1:
        sections.append("云端未返回表格记录。")
    return "\n\n".join(sections)


def format_lock_options(options: Sequence[Mapping[str, Any]]) -> str:
    lines = ["当前可用锁班类型："]
    for item in options:
        label = str(item.get("label") or item.get("displayLabel") or item.get("value") or "").strip()
        value = str(item.get("value") or "").strip()
        if label:
            lines.append(f"{label}（代码：{value}）" if value else label)
    if len(lines) == 1:
        lines.append("云端未返回可用锁班类型。")
    return "\n".join(lines)


def _format_table(table: Mapping[str, Any]) -> str:
    title = str(table.get("title") or table.get("id") or "表格").strip()
    rows = table.get("rows")
    rows = rows if isinstance(rows, list) else []
    if not rows:
        return f"{title}\n无记录"
    blocks = [title]
    for index, row in enumerate(rows, 1):
        if isinstance(row, Mapping):
            fields = []
            for key, value in row.items():
                fields.append(f"{key}：{_display(value)}")
            blocks.append((f"第 {index} 条\n" if len(rows) > 1 else "") + "\n".join(fields))
        else:
            blocks.append(f"第 {index} 条：{_display(row)}")
    return "\n\n".join(blocks)


def _display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (Mapping, list, tuple)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)
