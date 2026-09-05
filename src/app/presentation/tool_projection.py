from __future__ import annotations

import json
from collections.abc import Mapping


TOOL_LABELS: Mapping[str, str] = {
    "history_query": "历史查询",
    "schedule_create": "创建提醒",
    "schedule_list": "查看提醒",
    "schedule_delete": "取消提醒",
    "knowledge_search": "知识库检索",
    "document_read": "文档查询",
    "status_read": "状态读取",
}


def tool_label(name: str) -> str:
    normalized = str(name or "").strip()
    if normalized in TOOL_LABELS:
        return TOOL_LABELS[normalized]
    if normalized.startswith("schedule_"):
        return "日程工具"
    return TOOL_LABELS.get(normalized, "工具")


def tool_call_detail(name: str, raw_arguments: str) -> str:
    arguments = _read_object(raw_arguments)
    if name == "history_query":
        if arguments.get("all_history"):
            return "全部历史"
        if arguments.get("days"):
            return f"最近 {arguments['days']} 天"
    if name == "schedule_create" and arguments.get("name"):
        return str(arguments["name"])
    if name in {"knowledge_search", "document_read"}:
        query = arguments.get("query") or arguments.get("path")
        if query:
            return str(query)
    return ""


def tool_result_detail(name: str, raw_output: str) -> str:
    result = _read_object(raw_output)
    if name == "history_query" and "count" in result:
        return f"找到 {result['count']} 条消息"
    if name == "schedule_create" and result.get("task_id"):
        return f"已创建任务 {result['task_id']}"
    if name == "schedule_delete" and result.get("deleted"):
        return "已取消"
    if name == "knowledge_search" and "count" in result:
        return f"找到 {result['count']} 条资料"
    if name == "document_read" and result.get("title"):
        return f"已读取：{result['title']}"
    if name == "status_read" and result.get("status"):
        return f"当前状态：{result['status']}"
    return "已完成"


def tool_failure_detail(name: str) -> str:
    """Keep implementation errors out of the user-facing terminal projection."""
    if name == "history_query":
        return "历史查询未完成"
    if name.startswith("schedule_"):
        return "日程操作未完成"
    if name == "knowledge_search":
        return "知识库检索未完成"
    if name == "document_read":
        return "文档查询未完成"
    if name == "status_read":
        return "状态读取未完成"
    return "工具执行失败"


def _read_object(raw_value: str) -> dict[str, object]:
    try:
        value = json.loads(raw_value or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}
