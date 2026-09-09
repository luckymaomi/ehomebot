from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from .contracts import UniversalQueryResult


def format_result(command_kind: str, result: UniversalQueryResult) -> str:
    data = result.result
    if command_kind == "caac_count":
        summary = data.get("summary")
        summary = summary if isinstance(summary, dict) else {}
        total = summary.get("total", summary.get("recordCount", 0))
        return _inline(total) or "0"
    tables = data.get("tables")
    tables = tables if isinstance(tables, list) else []
    if command_kind == "background":
        return _format_background(tables)
    if command_kind == "qualification":
        return _format_qualification(tables, data.get("summary"))
    title = {
        "flight_stats": "飞行经历查询结果",
    }.get(command_kind, "万能查询结果")
    sections = [title]
    for table in tables:
        if not isinstance(table, dict):
            continue
        sections.append(_format_table(table))
    if len(sections) == 1:
        sections.append("云端未返回表格记录。")
    return "\n\n".join(sections)


def format_lock_result(
    result: UniversalQueryResult,
    *,
    staff_name: str,
    lock_label: str,
    start_date: str,
    end_date: str,
) -> str:
    data = result.result
    summary = data.get("summary")
    summary = summary if isinstance(summary, Mapping) else {}
    tables = data.get("tables")
    tables = tables if isinstance(tables, list) else []
    outcome = _inline(summary.get("outcome"))
    conflict_count = _integer(summary.get("conflictCount"))
    subject = f"{_inline(staff_name)}，{_inline(lock_label)}，{_inline(start_date)} 至 {_inline(end_date)}"
    if conflict_count > 0 or "冲突" in outcome:
        reason = _conflict_reason(tables) or "门户未返回具体冲突原因"
        return f"锁班冲突：{subject}。原因：{reason}。"
    statuses = summary.get("lockStatuses")
    statuses = statuses if isinstance(statuses, list) else []
    status = " ".join(_inline(value) for value in statuses if _inline(value))
    if outcome == "提交成功" or status == "待审批":
        suffix = f"，状态：{status}" if status else ""
        return f"锁班提交成功：{subject}{suffix}。"
    reason = outcome or "云端未返回明确的成功或冲突结果"
    return f"锁班失败：{subject}。原因：{reason}。"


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


def _format_background(tables: Sequence[Any]) -> str:
    sections: list[str] = []
    for table in tables:
        if not isinstance(table, Mapping):
            continue
        title = _inline(table.get("title") or table.get("id") or "信息")
        rows = table.get("rows")
        rows = rows if isinstance(rows, list) else []
        formatted_rows: list[str] = []
        for index, row in enumerate(rows, 1):
            if not isinstance(row, Mapping):
                value = _inline(row)
                if value:
                    formatted_rows.append(value)
                continue
            fields = [
                f"{_inline(key)}：{value}"
                for key, raw_value in row.items()
                if (value := _inline(raw_value))
            ]
            if fields:
                prefix = f"第{index}条，" if len(rows) > 1 else ""
                formatted_rows.append(prefix + "，".join(fields))
        if formatted_rows:
            sections.append(f"{title}：" + "；".join(formatted_rows))
    if not sections:
        return "未查询到人员背景信息。"
    return "人员背景查询结果：" + "；".join(sections) + "。"


def _format_qualification(tables: Sequence[Any], raw_summary: Any) -> str:
    names: list[str] = []
    seen: set[str] = set()
    for table in tables:
        if not isinstance(table, Mapping):
            continue
        rows = table.get("rows")
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, Mapping):
                continue
            name = _inline(row.get("姓名"))
            if name and name not in seen:
                seen.add(name)
                names.append(name)
    if names:
        return " ".join(names)
    summary = raw_summary if isinstance(raw_summary, Mapping) else {}
    if _integer(summary.get("total", summary.get("recordCount"))) > 0:
        return "资质查询结果缺少姓名字段。"
    return "未查询到符合该资质的人员。"


def _conflict_reason(tables: Sequence[Any]) -> str:
    reasons: list[str] = []
    for table in tables:
        if not isinstance(table, Mapping) or str(table.get("id") or "") != "conflicts":
            continue
        rows = table.get("rows")
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, Mapping):
                continue
            for key, value in row.items():
                label = _inline(key)
                text = _inline(value)
                if text and any(word in label for word in ("冲突", "原因", "说明")) and text not in reasons:
                    reasons.append(text)
    return "；".join(reasons)


def _display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (Mapping, list, tuple)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def _inline(value: Any) -> str:
    return re.sub(r"\s+", " ", _display(value)).strip()


def _integer(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0
