from __future__ import annotations

import re
from datetime import datetime

from .contracts import UniversalQueryCommand


class UniversalQueryParseError(ValueError):
    pass


class UniversalQueryParser:
    _FLIGHT = re.compile(
        r"^查\s+飞行经历\s+(\S+)\s+(\d{4}[/-]\d{1,2}[/-]\d{1,2})\s*-\s*(\d{4}[/-]\d{1,2}[/-]\d{1,2})$",
        re.IGNORECASE,
    )
    _BACKGROUND = re.compile(r"^查\s+背景\s+(\S+)$", re.IGNORECASE)
    _QUALIFICATION = re.compile(r"^查\s+资质\s+(\S+)$", re.IGNORECASE)
    _LOCK_SUBMIT = re.compile(
        r"^锁班\s+(\S+)\s+(.+?)\s+(\d{4}[/-]\d{1,2}[/-]\d{1,2})\s*-\s*(\d{4}[/-]\d{1,2}[/-]\d{1,2})(?:\s+(.+))?$",
        re.IGNORECASE,
    )

    @classmethod
    def is_candidate(cls, text: str) -> bool:
        value = str(text or "").strip()
        return value == "锁班" or value.startswith("锁班 ") or value.startswith("查 ")

    @classmethod
    def parse(cls, text: str) -> UniversalQueryCommand:
        value = " ".join(str(text or "").strip().split())
        if value == "锁班":
            return UniversalQueryCommand("lock_types", {})

        match = cls._FLIGHT.fullmatch(value)
        if match:
            return UniversalQueryCommand(
                "flight_stats",
                {
                    "staff_name": match.group(1),
                    "startStr": cls._date(match.group(2)),
                    "endStr": cls._date(match.group(3)),
                },
            )

        match = cls._BACKGROUND.fullmatch(value)
        if match:
            return UniversalQueryCommand("background", {"staff_name": match.group(1)})

        match = cls._QUALIFICATION.fullmatch(value)
        if match:
            return UniversalQueryCommand("qualification", {"operQualArray": match.group(1)})

        if value.casefold() == "查 caac 注册人员".casefold():
            return UniversalQueryCommand("caac_count", {})

        match = cls._LOCK_SUBMIT.fullmatch(value)
        if match:
            start = cls._date(match.group(3))
            end = cls._date(match.group(4))
            if end < start:
                raise UniversalQueryParseError("锁班结束日期不能早于开始日期。")
            parameters = {
                "staff_name": match.group(1),
                "lock_label": match.group(2).strip(),
                "start_date": start,
                "end_date": end,
            }
            if match.group(5):
                parameters["lockRemark"] = match.group(5).strip()
            return UniversalQueryCommand("lock_submit", parameters)

        raise UniversalQueryParseError(
            "命令格式不正确。示例：查 飞行经历 姓名 2025/1/1-2026/1/1；查 背景 姓名；"
            "查 资质 RAMA；查 CAAC 注册人员；锁班；锁班 姓名 地面休息 2026/11/1-2026/11/1 [备注内容]。"
        )

    @staticmethod
    def _date(value: str) -> str:
        try:
            return datetime.strptime(value.replace("/", "-"), "%Y-%m-%d").date().isoformat()
        except ValueError as error:
            raise UniversalQueryParseError(f"日期格式无效：{value}，请使用 YYYY/M/D 或 YYYY-MM-DD。") from error
