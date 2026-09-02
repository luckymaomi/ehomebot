from __future__ import annotations

import json
from pathlib import Path

from .models import DateRange
from .xlsx import ImportInstruction, WorkbookFormatError, read_import_instructions


def _read_json(path: Path):
    path = Path(path)
    try:
        if str(path) == "-":
            import sys
            return json.load(sys.stdin)
        with path.open("r", encoding="utf-8") as stream:
            return json.load(stream)
    except FileNotFoundError as exc:
        raise WorkbookFormatError(f"找不到导入计划：{path}") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorkbookFormatError(f"无法读取 JSON 导入计划：{path}") from exc


def read_json_instructions(path: Path) -> list[ImportInstruction]:
    payload = _read_json(Path(path))
    if not isinstance(payload, dict):
        raise WorkbookFormatError("JSON 导入计划必须是对象")
    version = payload.get("schema_version", "1.0")
    if str(version) != "1.0":
        raise WorkbookFormatError(f"不支持的 JSON 计划版本：{version}")
    rows = payload.get("sessions")
    if not isinstance(rows, list) or not rows:
        raise WorkbookFormatError("JSON 导入计划缺少 sessions 数组")

    instructions: list[ImportInstruction] = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise WorkbookFormatError(f"JSON 计划第 {index} 项必须是对象")
        conversation_id = str(row.get("conversation_id", "")).strip()
        conversation_type = str(row.get("conversation_type", "")).strip()
        if not conversation_id:
            raise WorkbookFormatError(f"JSON 计划第 {index} 项缺少 conversation_id")
        if conversation_type not in {"personal", "group"}:
            raise WorkbookFormatError(f"JSON 计划第 {index} 项 conversation_type 必须为 personal 或 group")
        start = str(row.get("start_date", "")).strip()
        end = str(row.get("end_date", "")).strip()
        if not start or not end:
            raise WorkbookFormatError(f"JSON 计划第 {index} 项必须填写 start_date 和 end_date")
        try:
            date_range = DateRange.parse(start, end)
        except ValueError as exc:
            raise WorkbookFormatError(f"JSON 计划第 {index} 项日期无效：{exc}") from exc
        name = str(row.get("conversation_title", row.get("conversation_name", "")) or "").strip()
        instructions.append(ImportInstruction(conversation_id, name, conversation_type, date_range))
    return instructions


def read_plan(path: Path) -> list[ImportInstruction]:
    path = Path(path)
    if str(path) == "-" or path.suffix.lower() == ".json":
        return read_json_instructions(path)
    return read_import_instructions(path)
