from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.utils.datetime import from_excel

from .models import ConversationRef, DateRange

WORKSHEET_NAME = "导入数据"
IMPORT_HEADERS = ("会话ID", "会话名称", "开始日期", "结束日期", "类别")
CATEGORY_TO_TYPE = {"个人": "personal", "群聊": "group"}
TYPE_TO_CATEGORY = {value: key for key, value in CATEGORY_TO_TYPE.items()}


class WorkbookFormatError(ValueError):
    """导入工作簿不符合当前五列合同。"""


@dataclass(frozen=True)
class ImportInstruction:
    conversation_id: str
    conversation_name: str
    conversation_type: str
    date_range: DateRange


def _text(value: Any, *, date_value: bool = False) -> str:
    if value is None:
        return ""
    if date_value:
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, (int, float)):
            try:
                converted = from_excel(value)
            except (TypeError, ValueError, OverflowError):
                converted = None
            if isinstance(converted, datetime):
                return converted.date().isoformat()
            if isinstance(converted, date):
                return converted.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _select_import_sheet(workbook):
    ordered = []
    if WORKSHEET_NAME in workbook.sheetnames:
        ordered.append(workbook[WORKSHEET_NAME])
    ordered.extend(sheet for sheet in workbook.worksheets if sheet.title != WORKSHEET_NAME)

    inspected = []
    for sheet in ordered:
        header = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
        actual = tuple(_text(value) for value in (header or ()))
        inspected.append((sheet.title, actual))
        indexes = {name: index for index, name in enumerate(actual) if name}
        if all(name in indexes for name in IMPORT_HEADERS):
            return sheet, indexes

    details = "；".join(
        f"{title}：{' / '.join(header) if header else '空工作表'}"
        for title, header in inspected
    )
    raise WorkbookFormatError(
        f"找不到包含表头 {' / '.join(IMPORT_HEADERS)} 的工作表"
        + (f"；当前为 {details}" if details else "")
    )


def read_import_rows(path: Path) -> list[dict[str, str]]:
    path = Path(path)
    if not path.is_file():
        raise WorkbookFormatError(f"找不到导入文件：{path}")
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise WorkbookFormatError(f"无法读取 XLSX 文件：{path}") from exc
    try:
        sheet, indexes = _select_import_sheet(workbook)
        result = []
        for values in sheet.iter_rows(min_row=2, values_only=True):
            values = tuple(values or ())
            def value(header: str) -> Any:
                index = indexes[header]
                return values[index] if index < len(values) else ""

            row = {
                "会话ID": _text(value("会话ID")),
                "会话名称": _text(value("会话名称")),
                "开始日期": _text(value("开始日期"), date_value=True),
                "结束日期": _text(value("结束日期"), date_value=True),
                "类别": _text(value("类别")),
            }
            if any(row.values()):
                result.append(row)
        return result
    finally:
        workbook.close()


def read_import_instructions(path: Path) -> list[ImportInstruction]:
    instructions = []
    for row_number, row in enumerate(read_import_rows(path), 2):
        if not row["开始日期"] and not row["结束日期"]:
            continue
        conversation_id = row["会话ID"]
        if not conversation_id:
            raise WorkbookFormatError(f"第 {row_number} 行缺少会话ID")
        conversation_type = CATEGORY_TO_TYPE.get(row["类别"])
        if conversation_type is None:
            raise WorkbookFormatError(f"第 {row_number} 行类别必须为个人或群聊")
        if not row["开始日期"] or not row["结束日期"]:
            raise WorkbookFormatError(f"第 {row_number} 行必须填写开始日期和结束日期")
        try:
            date_range = DateRange.parse(row["开始日期"], row["结束日期"])
        except ValueError as exc:
            raise WorkbookFormatError(f"第 {row_number} 行日期无效：{exc}") from exc
        instructions.append(ImportInstruction(conversation_id, row["会话名称"], conversation_type, date_range))
    if not instructions:
        raise WorkbookFormatError("导入表没有可导出的数据行")
    return instructions


def write_conversation_template(path: Path, conversations: list[ConversationRef]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = WORKSHEET_NAME
    sheet.append(list(IMPORT_HEADERS))
    for conversation in conversations:
        sheet.append([str(conversation.conversation_id), conversation.conversation_title, None, None,
                      TYPE_TO_CATEGORY[conversation.conversation_type]])
        sheet.cell(sheet.max_row, 1).number_format = "@"
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:E{max(1, sheet.max_row)}"
    for column, width in {"A": 24, "B": 36, "C": 16, "D": 16, "E": 12}.items():
        sheet.column_dimensions[column].width = width
    workbook.save(path)
    workbook.close()
    return path
