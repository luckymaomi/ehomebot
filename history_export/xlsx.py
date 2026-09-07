from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.utils.datetime import from_excel

from history.eim.models import ConversationRef, LOCAL_ZONE


WORKSHEET_NAME = "会话目录"
IMPORT_HEADERS = ("会话ID", "会话名称", "开始日期", "结束日期", "类别")
CATEGORY_TO_TYPE = {"个人": "personal", "群聊": "group"}
TYPE_TO_CATEGORY = {value: key for key, value in CATEGORY_TO_TYPE.items()}


class WorkbookFormatError(ValueError):
    """会话计划表不符合五列合同。"""


@dataclass(frozen=True, slots=True)
class DateRange:
    start_date: date | None
    end_date: date | None

    @classmethod
    def parse(cls, start_text: str, end_text: str) -> "DateRange":
        try:
            start = date.fromisoformat(start_text) if start_text else None
            end = date.fromisoformat(end_text) if end_text else None
        except ValueError as exc:
            raise ValueError("日期必须使用 YYYY-MM-DD") from exc
        if start and end and start > end:
            raise ValueError("开始日期不能晚于结束日期")
        return cls(start, end)

    @property
    def start_datetime(self) -> datetime | None:
        return datetime.combine(self.start_date, datetime.min.time(), LOCAL_ZONE) if self.start_date else None

    @property
    def end_datetime(self) -> datetime | None:
        if self.end_date is None:
            return None
        return datetime.combine(self.end_date + timedelta(days=1), datetime.min.time(), LOCAL_ZONE)


@dataclass(frozen=True, slots=True)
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
            if isinstance(converted, (datetime, date)):
                return converted.date().isoformat() if isinstance(converted, datetime) else converted.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _select_sheet(workbook):
    sheets = []
    if WORKSHEET_NAME in workbook.sheetnames:
        sheets.append(workbook[WORKSHEET_NAME])
    sheets.extend(sheet for sheet in workbook.worksheets if sheet.title != WORKSHEET_NAME)
    inspected = []
    for sheet in sheets:
        header = tuple(_text(value) for value in next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ()))
        inspected.append((sheet.title, header))
        indexes = {name: index for index, name in enumerate(header) if name}
        if all(name in indexes for name in IMPORT_HEADERS):
            return sheet, indexes
    details = "；".join(f"{name}：{' / '.join(header) if header else '空工作表'}" for name, header in inspected)
    raise WorkbookFormatError("找不到包含表头 " + " / ".join(IMPORT_HEADERS) + (f"；当前为 {details}" if details else ""))


def read_import_instructions(path: Path) -> list[ImportInstruction]:
    path = Path(path)
    if not path.is_file():
        raise WorkbookFormatError(f"找不到会话计划表：{path}")
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise WorkbookFormatError(f"无法读取 Excel 文件：{path}") from exc
    try:
        sheet, indexes = _select_sheet(workbook)
        instructions = []
        for row_number, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
            values = tuple(values or ())
            def value(header: str):
                index = indexes[header]
                return values[index] if index < len(values) else ""
            row = {
                "会话ID": _text(value("会话ID")),
                "会话名称": _text(value("会话名称")),
                "开始日期": _text(value("开始日期"), date_value=True),
                "结束日期": _text(value("结束日期"), date_value=True),
                "类别": _text(value("类别")),
            }
            if not any(row.values()):
                continue
            if not row["会话ID"]:
                raise WorkbookFormatError(f"第 {row_number} 行缺少会话ID")
            kind = CATEGORY_TO_TYPE.get(row["类别"])
            if kind is None:
                raise WorkbookFormatError(f"第 {row_number} 行类别必须为个人或群聊")
            try:
                date_range = DateRange.parse(row["开始日期"], row["结束日期"])
            except ValueError as exc:
                raise WorkbookFormatError(f"第 {row_number} 行日期无效：{exc}") from exc
            instructions.append(ImportInstruction(row["会话ID"], row["会话名称"], kind, date_range))
        if not instructions:
            raise WorkbookFormatError("会话计划表没有可导出的数据行")
        return instructions
    finally:
        workbook.close()


def write_conversation_template(path: Path, conversations: list[ConversationRef]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = WORKSHEET_NAME
    sheet.append(list(IMPORT_HEADERS))
    for conversation in conversations:
        sheet.append([
            str(conversation.conversation_id),
            conversation.conversation_title,
            None,
            None,
            TYPE_TO_CATEGORY[conversation.conversation_type],
        ])
        sheet.cell(sheet.max_row, 1).number_format = "@"
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:E{max(1, sheet.max_row)}"
    for column, width in {"A": 24, "B": 36, "C": 16, "D": 16, "E": 12}.items():
        sheet.column_dimensions[column].width = width
    workbook.save(path)
    workbook.close()
    return path
