from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from .contracts import PreparedLock, UniversalQueryResult


def format_result(command_kind: str, result: UniversalQueryResult, *, account_name: str = "") -> str:
    data = result.result
    if command_kind == "oa_count":
        return _format_oa_count(result, account_name=account_name)
    if command_kind == "oa_read":
        return _format_oa_read(result)
    tables = data.get("tables")
    tables = tables if isinstance(tables, list) else []
    if command_kind == "background":
        return _format_background(tables)
    raise ValueError("不支持的万能查询结果类型。")


def _format_oa_count(result: UniversalQueryResult, *, account_name: str = "") -> str:
    summary = result.result.get("summary")
    summary = summary if isinstance(summary, Mapping) else {}
    total = _integer(summary.get("unread", summary.get("total", summary.get("count"))))
    eligible = _integer(summary.get("eligible", summary.get("processable")))
    skipped = _integer(summary.get("skipped"))
    details = []
    if str(account_name).strip():
        details.append(f"姓名：{str(account_name).strip()}")
    details.append(f"未读OA：{total}条")
    if eligible or skipped:
        details.append(f"可处理{eligible}条")
    if skipped:
        details.append(f"跳过{skipped}条")
    return "；".join(details) + "。"


def _format_oa_read(result: UniversalQueryResult) -> str:
    summary = result.result.get("summary")
    summary = summary if isinstance(summary, Mapping) else {}
    read_count = _integer(summary.get("success", summary.get("read", summary.get("readCount", summary.get("processed", summary.get("processedCount"))))))
    remaining_value = summary.get("remaining", summary.get("remainingCount", summary.get("unread")))
    remaining = _integer(remaining_value) if remaining_value is not None else 0
    if remaining_value is None:
        remaining = max(0, _integer(summary.get("eligible", summary.get("total"))) - read_count)
    return f"OA已阅{read_count}条；剩余{remaining}条需要自己处理。"


def format_lock_preview(request: PreparedLock) -> str:
    return (
        "请核对锁班信息：\n"
        f"姓名：{request.staff_name}（员工号 {request.staff_number}）\n"
        f"类型：{request.lock_label}\n"
        f"开始：{request.start_date} 08:59\n"
        f"结束：{request.end_date} 19:59\n"
        f"备注：{request.remark or '使用门户默认原因'}\n"
        "操作：提交后通过并确认已锁。\n"
        "10分钟内回复“确认”执行，回复“取消”放弃；仅接受本会话发起人确认。"
    )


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
