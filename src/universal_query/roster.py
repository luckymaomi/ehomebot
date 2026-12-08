from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


ROSTER_SCHEMA_VERSION = 1
DEFAULT_ROSTER_SOURCE = Path(__file__).resolve().parents[2] / "机组花名册.xlsx"


class CrewRosterError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class CrewRosterSyncResult:
    source_path: Path
    output_path: Path
    entry_count: int


def sync_crew_roster(source_path: Path, output_path: Path) -> CrewRosterSyncResult:
    source = Path(source_path).resolve()
    output = Path(output_path).resolve()
    if not source.is_file():
        raise CrewRosterError(f"未找到机组花名册：{source}")

    workbook = None
    try:
        workbook = load_workbook(source, read_only=True, data_only=True)
        worksheet = workbook.active
        headers = tuple(_cell_text(value) for value in next(worksheet.iter_rows(min_row=1, max_row=1, values_only=True)))
        try:
            staff_column = headers.index("员工号")
            name_column = headers.index("姓名")
        except ValueError as exc:
            raise CrewRosterError("机组花名册首行必须包含“员工号”和“姓名”两列表头。") from exc

        entries: list[dict[str, str]] = []
        seen_entries: set[tuple[str, str]] = set()
        names_by_staff_number: dict[str, str] = {}
        for row_number, row in enumerate(worksheet.iter_rows(min_row=2, values_only=True), start=2):
            staff_number = _staff_number(row[staff_column] if staff_column < len(row) else None)
            name = _cell_text(row[name_column] if name_column < len(row) else None)
            if not staff_number and not name:
                continue
            if not staff_number or not name:
                raise CrewRosterError(f"机组花名册第 {row_number} 行缺少员工号或姓名。")
            previous_name = names_by_staff_number.get(staff_number)
            if previous_name is not None and previous_name != name:
                raise CrewRosterError(f"机组花名册第 {row_number} 行的员工号对应多个姓名。")
            names_by_staff_number[staff_number] = name
            entry = (staff_number, name)
            if entry in seen_entries:
                continue
            seen_entries.add(entry)
            entries.append({"staff_number": staff_number, "name": name})
    except CrewRosterError:
        raise
    except Exception as exc:
        raise CrewRosterError(f"无法读取机组花名册：{exc}") from exc
    finally:
        if workbook is not None:
            workbook.close()

    if not entries:
        raise CrewRosterError("机组花名册没有可用的员工号和姓名记录。")

    source_stat = source.stat()
    payload = {
        "schema_version": ROSTER_SCHEMA_VERSION,
        "source_file": source.name,
        "source_modified_at": datetime.fromtimestamp(source_stat.st_mtime, timezone.utc).isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "entries": entries,
    }
    _atomic_write_json(output, payload)
    return CrewRosterSyncResult(source, output, len(entries))


class CrewRoster:
    """Reloads the private generated mapping when a manual sync replaces it."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._modified_ns: int | None = None
        self._names: dict[str, tuple[str, ...]] = {}

    def resolve(self, name: str) -> str:
        target = str(name or "").strip()
        if not target:
            raise CrewRosterError("姓名不能为空。")
        self._reload_if_changed()
        staff_numbers = self._names.get(target, ())
        if not staff_numbers:
            raise CrewRosterError(f"机组花名册中未找到姓名“{target}”，请先同步并核对姓名。")
        if len(staff_numbers) > 1:
            raise CrewRosterError(f"机组花名册中存在多个“{target}”，无法唯一确定员工号，请先整理花名册。")
        return staff_numbers[0]

    def match_name(self, text: str) -> tuple[str, str, str]:
        """Extract exactly one roster name; longer overlapping names take priority."""
        self._reload_if_changed()
        positions = [index for index, character in enumerate(text) if not character.isspace()]
        compact = "".join(text[index] for index in positions)
        matches = [(compact.index(name), name) for name in self._names if name in compact]
        matches = [(start, name) for start, name in matches if not any(
            len(other) > len(name) and other_start <= start and start + len(name) <= other_start + len(other)
            for other_start, other in matches
        )]
        if len(matches) != 1:
            raise CrewRosterError("请填写花名册中一位人员的完整姓名，当前无法唯一匹配。")
        start, name = matches[0]
        return name, self.resolve(name), text[:positions[start]] + text[positions[start + len(name) - 1] + 1:]

    def _reload_if_changed(self) -> None:
        try:
            modified_ns = self.path.stat().st_mtime_ns
        except FileNotFoundError as exc:
            raise CrewRosterError(
                "机组花名册映射尚未生成，请运行 python -X utf8 scripts/sync_crew_roster.py。"
            ) from exc
        if self._modified_ns == modified_ns:
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CrewRosterError("机组花名册映射无法读取，请重新运行同步脚本。") from exc
        names = _validate_mapping(payload)
        self._names = names
        self._modified_ns = modified_ns


def _validate_mapping(payload: Any) -> dict[str, tuple[str, ...]]:
    if not isinstance(payload, dict) or payload.get("schema_version") != ROSTER_SCHEMA_VERSION:
        raise CrewRosterError("机组花名册映射版本无效，请重新运行同步脚本。")
    raw_entries = payload.get("entries")
    if not isinstance(raw_entries, list) or not raw_entries:
        raise CrewRosterError("机组花名册映射没有可用记录，请重新运行同步脚本。")
    names: dict[str, list[str]] = {}
    for raw_entry in raw_entries:
        if not isinstance(raw_entry, dict):
            raise CrewRosterError("机组花名册映射格式无效，请重新运行同步脚本。")
        staff_number = str(raw_entry.get("staff_number") or "").strip()
        name = str(raw_entry.get("name") or "").strip()
        if not staff_number or not name:
            raise CrewRosterError("机组花名册映射存在空员工号或姓名，请重新运行同步脚本。")
        values = names.setdefault(name, [])
        if staff_number not in values:
            values.append(staff_number)
    return {name: tuple(values) for name, values in names.items()}


def _cell_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _staff_number(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).strip()
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value).strip()
    if not text:
        return ""
    try:
        decimal = Decimal(text)
    except InvalidOperation:
        return text
    if decimal == decimal.to_integral_value():
        return format(decimal.quantize(Decimal(1)), "f")
    return text


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            temporary_path = Path(stream.name)
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
