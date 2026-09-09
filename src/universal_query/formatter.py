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
    sections = []
    for table in tables:
        if not isinstance(table, dict):
            continue
        sections.append(_format_table(table))
    if not sections:
        return f"{title}\n\n云端未返回表格记录。"
    first_title = str(tables[0].get("title") or tables[0].get("id") or "").strip() if isinstance(tables[0], dict) else ""
    if first_title == title:
        return "\n\n".join(sections)
    return "\n\n".join([title, *sections])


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
    remark = lock_result_remark(result)
    remark_suffix = f"备注：{remark.rstrip('。')}。" if remark else "备注：门户未返回实际备注。"
    if conflict_count > 0 or "冲突" in outcome:
        reason = _conflict_reason(tables) or "门户未返回具体冲突原因"
        return f"锁班冲突：{subject}。原因：{reason.rstrip('。')}。{remark_suffix}"
    statuses = summary.get("lockStatuses")
    statuses = statuses if isinstance(statuses, list) else []
    status = " ".join(_inline(value) for value in statuses if _inline(value))
    if outcome == "提交成功" and status == "待审批":
        return "锁班第1步完成：已提交，状态为待审批。"
    reason = outcome or "云端未返回明确的成功或冲突结果"
    return f"锁班失败：{subject}。原因：{reason.rstrip('。')}。{remark_suffix}"


def lock_submission_state(result: UniversalQueryResult) -> str:
    summary = result.result.get("summary")
    summary = summary if isinstance(summary, Mapping) else {}
    outcome = _inline(summary.get("outcome"))
    if _integer(summary.get("conflictCount")) > 0 or "冲突" in outcome:
        return "conflict"
    statuses = summary.get("lockStatuses")
    statuses = statuses if isinstance(statuses, list) else []
    normalized = {_inline(value) for value in statuses if _inline(value)}
    return "pending" if outcome == "提交成功" and normalized == {"待审批"} else "failed"


def lock_result_remark(result: UniversalQueryResult) -> str:
    data = result.result
    summary = data.get("summary")
    summary = summary if isinstance(summary, Mapping) else {}
    remark = _inline(summary.get("remark"))
    if remark:
        return remark
    tables = data.get("tables")
    for table in tables if isinstance(tables, list) else []:
        if not isinstance(table, Mapping):
            continue
        rows = table.get("rows")
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, Mapping):
                continue
            remark = _inline(row.get("锁班原因") or row.get("备注"))
            if remark:
                return remark
    return ""


def format_lock_approval_result(
    result: UniversalQueryResult,
    *,
    staff_name: str,
    lock_label: str,
    start_date: str,
    end_date: str,
    remark: str,
) -> str:
    summary = result.result.get("summary")
    summary = summary if isinstance(summary, Mapping) else {}
    outcome = _inline(summary.get("outcome"))
    statuses = summary.get("lockStatuses")
    statuses = statuses if isinstance(statuses, list) else []
    normalized = {_inline(value) for value in statuses if _inline(value)}
    subject = f"{_inline(staff_name)}，{_inline(lock_label)}，{_inline(start_date)} 至 {_inline(end_date)}"
    actual_remark = (lock_result_remark(result) or _inline(remark) or "门户未返回实际备注").rstrip("。")
    if outcome == "通过成功" and normalized == {"已锁"}:
        return f"锁班成功：{subject}；已通过，状态为已锁。备注：{actual_remark}。"
    reason = outcome or "云端未确认目标已通过并处于已锁状态"
    return format_lock_approval_failure(reason, remark=actual_remark)


def format_lock_approval_failure(reason: str, *, remark: str) -> str:
    detail = _inline(reason).rstrip("。") or "云端未确认目标已通过并处于已锁状态"
    actual_remark = (_inline(remark) or "门户未返回实际备注").rstrip("。")
    return (
        "锁班未完成：第一步已提交且状态为待审批，第二步未确认通过并已锁。"
        f"原因：{detail}。备注：{actual_remark}。"
    )


def format_lock_options(options: Sequence[Mapping[str, Any]]) -> str:
    labels: list[str] = []
    for item in options:
        label = _inline(item.get("label") or item.get("displayLabel") or item.get("value"))
        if label:
            labels.append(label)
    if not labels:
        return "云端未返回可用锁班类型。"
    return " ".join(f"{index}.{label}" for index, label in enumerate(labels, 1))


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
        for row in rows:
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
                formatted_rows.append("，".join(fields))
        if formatted_rows:
            sections.append(f"{title}：" + "；".join(formatted_rows))
    if not sections:
        return "未查询到人员背景信息。"
    return "人员背景查询结果：" + "；".join(sections) + "。"


def _format_qualification(tables: Sequence[Any], raw_summary: Any) -> str:
    names = qualification_names_from_tables(tables)
    if names:
        return format_qualification_names(names)
    summary = raw_summary if isinstance(raw_summary, Mapping) else {}
    total = _integer(summary.get("total", summary.get("recordCount")))
    return f"总计{total}人" if total else "总计0人"


def qualification_names(result: UniversalQueryResult) -> list[str]:
    data = result.result
    tables = data.get("tables")
    return qualification_names_from_tables(tables if isinstance(tables, list) else [])


def qualification_names_from_tables(tables: Sequence[Any]) -> list[str]:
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
    return names


def format_qualification_names(names: Sequence[str]) -> str:
    unique: list[str] = []
    seen: set[str] = set()
    for name in names:
        value = _inline(name)
        if value and value not in seen:
            seen.add(value)
            unique.append(value)
    if not unique:
        return "总计0人"
    return f"总计{len(unique)}人\n" + " ".join(unique)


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
