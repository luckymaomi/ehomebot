from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from html import unescape
from typing import Any

from .contracts import UniversalQueryResult


def format_result(command_kind: str, result: UniversalQueryResult, *, account_name: str = "") -> str:
    data = result.result
    if command_kind == "annual_stats":
        return format_annual_stats(result)
    if command_kind == "oa_count":
        return _format_oa_count(result, account_name=account_name)
    if command_kind == "oa_read":
        return _format_oa_read(result)
    if command_kind == "caac_count":
        summary = data.get("summary")
        summary = summary if isinstance(summary, dict) else {}
        total = summary.get("total", summary.get("recordCount", 0))
        return _inline(total) or "0"
    tables = data.get("tables")
    tables = tables if isinstance(tables, list) else []
    if command_kind == "background":
        return _format_background(tables)
    if command_kind == "technical_level":
        return _format_personnel_rows("技术等级", tables)
    if command_kind == "operation_qualification":
        return _format_personnel_rows("运行资格", tables)
    if command_kind == "qualification":
        return _format_qualification(tables, data.get("summary"))
    if command_kind == "caac_language":
        return _format_caac_language(tables)
    if command_kind == "caac_captain_route":
        return _format_caac_captain_route(tables)
    if command_kind == "caac_emergency":
        return _format_caac_emergency(tables)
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


def format_annual_stats(result: UniversalQueryResult) -> str:
    row = _first_result_row(result)
    year = _inline(row.get("开始日期"))[:4] or _inline(row.get("日期")) or "未知"
    aircraft = _inline(row.get("技术信息"))
    if ":" in aircraft:
        aircraft = aircraft.split(":", 1)[0].strip()
    aircraft = aircraft or "未知"
    fields = (
        ("飞行经历", "飞行经历"),
        ("夜航经历", "夜航经历"),
        ("左座经历", "左座经历"),
        ("右座经历", "右座经历"),
        ("起落总数", "起落总数"),
        ("航线起落", "航线起落"),
        ("本场起落", "本场起落"),
        ("飞行时间", "飞行时间"),
        ("模拟机", "模拟机"),
        ("人工飞行时间", "人工飞行时间"),
    )
    values = [f"日期：{year}", f"执飞机型：{aircraft}"]
    values.extend(f"{label}：{_inline(row.get(key)) or '0'}" for label, key in fields)
    return "；".join(values) + "。"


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


def format_flight_count(
    stats_result: UniversalQueryResult,
    rows: Sequence[Mapping[str, Any]],
    staff_name: str,
    start_month: date,
    end_month: date,
) -> str:
    row = _first_result_row(stats_result)
    period = _month_range_label(start_month, end_month)
    metric_period = f"{start_month.month}月" if start_month == end_month else f"{start_month.month}月-{end_month.month}月"
    groups: dict[tuple[str, str, str, str], Mapping[str, Any]] = {}
    for item in rows:
        number = _inline(item.get("航班号"))
        if not number:
            continue
        key = (
            _inline(item.get("日期")),
            number,
            _inline(item.get("离场")),
            _inline(item.get("到达")),
        )
        groups.setdefault(key, item)
    details = [
        f"日期：{date_text}；航班号：{number}；离场{departure}到达{arrival}；"
        for (date_text, number, departure, arrival) in groups
    ]
    result = (
        f"已为您查询到：{_inline(staff_name)}在{period}飞了\"{len(groups)}\"班，"
        f"{metric_period}飞行经历：{_inline(row.get('飞行经历')) or '0'}；"
        f"左座经历：{_inline(row.get('左座经历')) or '0'}；"
        f"飞行时间：{_inline(row.get('飞行时间')) or '0'}；"
        f"起落总数：{_inline(row.get('起落总数')) or '0'}。\n\n以下是具体航班明细："
    )
    return result + ("\n" + "\n".join(details) if details else "无。")


def _first_result_row(result: UniversalQueryResult) -> Mapping[str, Any]:
    tables = result.result.get("tables")
    for table in tables if isinstance(tables, list) else []:
        if not isinstance(table, Mapping):
            continue
        rows = table.get("rows")
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, Mapping):
                return row
    return {}


def _month_range_label(start_month: date, end_month: date) -> str:
    start = f"{start_month.year}年{start_month.month}月"
    end = f"{end_month.year}年{end_month.month}月"
    return start if start_month == end_month else f"{start}-{end}"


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


def _format_personnel_rows(title: str, tables: Sequence[Any]) -> str:
    records: list[str] = []
    for table in tables:
        if not isinstance(table, Mapping):
            continue
        rows = table.get("rows")
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, Mapping):
                continue
            fields: list[str] = []
            for key, raw_value in row.items():
                label = _inline(key)
                value = _inline(raw_value)
                if not value or label in {"#", "序号", "选择"}:
                    continue
                fields.append(f"{label}：{value}")
            if fields:
                records.append("，".join(fields))
    if not records:
        return f"{title}：无记录"
    return f"{title}：" + "；".join(records)


def _format_qualification(tables: Sequence[Any], raw_summary: Any) -> str:
    names = qualification_names_from_tables(tables)
    if names:
        return format_qualification_names(names)
    summary = raw_summary if isinstance(raw_summary, Mapping) else {}
    total = _integer(summary.get("total", summary.get("recordCount")))
    return f"总计{total}人" if total else "总计0人"


_CAAC_ROUTE_LABELS = {
    "CHECKLINE": "检查航段",
    "CHECKPLACE": "检查地点",
    "EXAMINER": "检查员",
    "CHECKDATE": "检查日期",
    "LASTEXPDATE": "到期日期",
    "RESULT": "检查状态",
    "CHECK_ID": "检查记录ID",
}


def _find_table(tables: Sequence[Any], *identifiers: str) -> Mapping[str, Any] | None:
    targets = {value.casefold() for value in identifiers}
    for table in tables:
        if not isinstance(table, Mapping):
            continue
        values = {
            str(table.get("id") or "").casefold(),
            str(table.get("title") or "").casefold(),
        }
        if values & targets:
            return table
    return None


def _detail_row(tables: Sequence[Any]) -> Mapping[str, Any]:
    table = _find_table(tables, "pilot-detail", "飞行员详情")
    if not table:
        return {}
    rows = table.get("rows")
    if not isinstance(rows, list):
        return {}
    return next((row for row in rows if isinstance(row, Mapping)), {})


def _format_caac_language(tables: Sequence[Any]) -> str:
    row = _detail_row(tables)
    direct = _compact(row.get("执照备注") or row.get("licenseRemark"))
    if direct:
        return f"执照备注：{direct}"

    parts: list[str] = []
    for level_key, date_key, label in (
        ("englishLevel", "validDate", "英语语言能力"),
        ("chineseLevel", "chineseLevelValidDate", "汉语语言能力"),
    ):
        level = _compact(row.get(level_key))
        if not level:
            continue
        if not level.endswith("级"):
            level += "级"
        line = f"{label} {level}，无线电通信资格"
        valid_date = _caac_date(row.get(date_key))
        if valid_date:
            line += f"，有效期至 {valid_date}"
        parts.append(line)
    license_limit = _compact(row.get("licenseLimit"))
    if license_limit:
        parts.append(license_limit)
    if not parts:
        return "执照备注：未查询到执照备注。"
    return "执照备注：" + "；".join(parts)


def _format_caac_captain_route(tables: Sequence[Any]) -> str:
    table = _find_table(tables, "detail-jzhxinfos", "jzhxinfos", "机长航线")
    rows = table.get("rows") if table else []
    rows = rows if isinstance(rows, list) else []
    records: list[str] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        fields: list[str] = []
        for key, value in row.items():
            if str(key) == "CHECK_ID":
                continue
            text = _caac_date(value) if str(key) in {"CHECKDATE", "LASTEXPDATE"} else _compact(value)
            if not text:
                continue
            label = _CAAC_ROUTE_LABELS.get(str(key), str(key))
            fields.append(f"{label}：{text}")
        if fields:
            records.append("；".join(fields))
    if not records:
        return "机长航线：无记录。"
    return "机长航线：" + "\n".join(records)


def _format_caac_emergency(tables: Sequence[Any]) -> str:
    table = _find_table(tables, "detail-yjscinfos", "yjscinfos", "应急生存")
    rows = table.get("rows") if table else []
    rows = rows if isinstance(rows, list) else []
    records: list[str] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        fields = (
            ("训练地点", _compact(row.get("CHECKPLACE"))),
            ("训练日期", _caac_date(row.get("CHECKDATE"))),
            ("到期日期", _caac_date(row.get("LASTEXPDATE"))),
            ("检查状态", _compact(row.get("RESULT"))),
            ("检查记录ID", _compact(row.get("CHECK_ID"))),
        )
        text = "；".join(f"{label}：{value}" for label, value in fields if value)
        if text:
            records.append(text)
    if not records:
        return "应急生存：无记录。"
    return "应急生存：\n" + "\n".join(f"{index}. {record}" for index, record in enumerate(records, start=1))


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


def _compact(value: Any) -> str:
    text = unescape(_display(value))
    text = re.sub(r"(?i)</?br\s*/?>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _caac_date(value: Any) -> str:
    text = _compact(value)
    if re.fullmatch(r"\d{12,14}", text):
        try:
            return datetime.fromtimestamp(int(text) / 1000, timezone(timedelta(hours=8))).date().isoformat()
        except (OSError, OverflowError, ValueError):
            pass
    return text


def _integer(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0
