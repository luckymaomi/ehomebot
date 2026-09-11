from __future__ import annotations

import re
from datetime import date, datetime

from .contracts import UniversalQueryCommand


class UniversalQueryParseError(ValueError):
    pass


_QUALIFICATION_TOKEN = re.compile(r"^[A-Za-z0-9]+$")


def parse_qualification_expression(value: str) -> tuple[tuple[str, str], ...]:
    """Parse a left-associative qualification union/difference expression."""
    expression = re.sub(r"\s*([+-])\s*", r"\1", str(value or "").strip()).upper()
    if not expression:
        raise UniversalQueryParseError("资质表达式不能为空。")
    parts = re.split(r"([+-])", expression)
    terms: list[tuple[str, str]] = []
    for index in range(0, len(parts), 2):
        term = parts[index]
        if not _QUALIFICATION_TOKEN.fullmatch(term):
            raise UniversalQueryParseError("资质表达式格式不正确，只支持代码之间使用 + 或 - 连接。")
        operator = "+" if index == 0 else parts[index - 1]
        terms.append((term, operator))
    return tuple(terms)


class UniversalQueryParser:
    _FLIGHT = re.compile(
        r"^查\s+飞行经历\s+(\S+)\s+(\d{4}[/-]\d{1,2}[/-]\d{1,2})\s*-\s*(\d{4}[/-]\d{1,2}[/-]\d{1,2})$",
        re.IGNORECASE,
    )
    _BACKGROUND = re.compile(r"^查\s+背景\s+(\S+)$", re.IGNORECASE)
    _TECHNICAL_LEVEL = re.compile(r"^查\s+技术等级\s+(\S+)$", re.IGNORECASE)
    _OPERATION_QUALIFICATION = re.compile(r"^查\s+运行资格\s+(\S+)$", re.IGNORECASE)
    _ANNUAL_STATS = re.compile(r"^年度统计\s+(\S+)\s+(\d{4})$", re.IGNORECASE)
    _FLIGHT_COUNT = re.compile(
        r"^飞了多少班\s+(\S+)\s+(\d{4})[/-](\d{1,2})(?:\s*-\s*(\d{4})[/-](\d{1,2}))?$",
        re.IGNORECASE,
    )
    _FLIGHT_COUNT_YEAR = re.compile(r"^飞了多少班\s+(\S+)\s+(\d{4})$", re.IGNORECASE)
    _CAAC_LANGUAGE = re.compile(r"^查\s+CAAC\s+语言\s+(\S+)$", re.IGNORECASE)
    _CAAC_CAPTAIN_ROUTE = re.compile(r"^查\s+CAAC\s+机长航线\s+(\S+)$", re.IGNORECASE)
    _CAAC_EMERGENCY = re.compile(r"^查\s+CAAC\s+应急$", re.IGNORECASE)
    _OA_READ = re.compile(r"^OA\s+已阅\s*(\d+)\s*条$", re.IGNORECASE)
    _QUALIFICATION = re.compile(r"^查\s+资质\s+(.+)$", re.IGNORECASE)
    _LOCK_SUBMIT = re.compile(
        r"^锁班\s+(\S+)\s+(.+?)\s+(\d{4}[/-]\d{1,2}[/-]\d{1,2})\s*-\s*(\d{4}[/-]\d{1,2}[/-]\d{1,2})(?:\s+(.+))?$",
        re.IGNORECASE,
    )

    @classmethod
    def is_candidate(cls, text: str) -> bool:
        value = str(text or "").strip()
        return (
            value == "锁班"
            or value.startswith("锁班 ")
            or value.startswith("查 ")
            or value.startswith("年度统计 ")
            or value.startswith("飞了多少班 ")
            or value.casefold() in {"查 我的oa", "oa 全部已阅"}
            or value.upper().startswith("OA 已阅")
        )

    @classmethod
    def parse(cls, text: str) -> UniversalQueryCommand:
        value = " ".join(str(text or "").strip().split())
        if value == "锁班":
            return UniversalQueryCommand("lock_types", {})

        if value.casefold() == "查 我的oa":
            return UniversalQueryCommand("oa_count", {})
        if value.casefold() == "oa 全部已阅":
            return UniversalQueryCommand("oa_read", {"count": 999999})
        match = cls._OA_READ.fullmatch(value)
        if match:
            count = int(match.group(1))
            if count < 1:
                raise UniversalQueryParseError("已阅数量必须是正整数。")
            return UniversalQueryCommand("oa_read", {"count": count})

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

        match = cls._TECHNICAL_LEVEL.fullmatch(value)
        if match:
            return UniversalQueryCommand("technical_level", {"staff_name": match.group(1)})

        match = cls._OPERATION_QUALIFICATION.fullmatch(value)
        if match:
            return UniversalQueryCommand("operation_qualification", {"staff_name": match.group(1)})

        match = cls._ANNUAL_STATS.fullmatch(value)
        if match:
            year = int(match.group(2))
            return UniversalQueryCommand(
                "annual_stats",
                {
                    "staff_name": match.group(1),
                    "year": str(year),
                    "startStr": f"{year:04d}-01-01",
                    "endStr": f"{year:04d}-12-31",
                },
            )

        match = cls._FLIGHT_COUNT.fullmatch(value)
        if match:
            start_year, start_month = int(match.group(2)), int(match.group(3))
            end_year = int(match.group(4) or start_year)
            end_month = int(match.group(5) or start_month)
            start = cls._month(start_year, start_month)
            end = cls._month(end_year, end_month)
            if end < start:
                raise UniversalQueryParseError("结束月份不能早于开始月份。")
            return UniversalQueryCommand(
                "flight_count",
                {
                    "staff_name": match.group(1),
                    "start_month": start.strftime("%Y-%m"),
                    "end_month": end.strftime("%Y-%m"),
                    "startStr": start.isoformat(),
                    "endStr": cls._month_end(end_year, end_month).isoformat(),
                },
            )

        match = cls._FLIGHT_COUNT_YEAR.fullmatch(value)
        if match:
            year = int(match.group(2))
            return UniversalQueryCommand(
                "flight_count",
                {
                    "staff_name": match.group(1),
                    "start_month": f"{year:04d}-01",
                    "end_month": f"{year:04d}-12",
                    "startStr": f"{year:04d}-01-01",
                    "endStr": f"{year:04d}-12-31",
                },
            )

        match = cls._CAAC_LANGUAGE.fullmatch(value)
        if match:
            return UniversalQueryCommand("caac_language", {"staff_name": match.group(1)})

        match = cls._CAAC_CAPTAIN_ROUTE.fullmatch(value)
        if match:
            return UniversalQueryCommand("caac_captain_route", {"staff_name": match.group(1)})

        if cls._CAAC_EMERGENCY.fullmatch(value):
            return UniversalQueryCommand("caac_emergency", {})

        match = cls._QUALIFICATION.fullmatch(value)
        if match:
            expression = re.sub(r"\s*([+-])\s*", r"\1", match.group(1)).upper()
            parse_qualification_expression(expression)
            return UniversalQueryCommand("qualification", {"qualification_expression": expression})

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
            "命令格式不正确。示例：查 飞行经历 姓名 2025/1/1-2026/1/1；年度统计 姓名 2026；"
            "飞了多少班 姓名 2026、2026/6 或 2026/6-2026/9；查 背景 姓名；"
            "查 技术等级 姓名；查 运行资格 姓名；"
            "查 资质 CAP+RAMA-RWAS（也支持 FO）；查 CAAC 注册人员；查 CAAC 语言 姓名；查 CAAC 机长航线 姓名；查 CAAC 应急；"
            "查 我的OA；OA 已阅X条；OA 全部已阅；"
            "锁班；锁班 姓名 地面休息 2026/11/1-2026/11/1 [备注内容]。"
        )

    @staticmethod
    def _date(value: str) -> str:
        try:
            return datetime.strptime(value.replace("/", "-"), "%Y-%m-%d").date().isoformat()
        except ValueError as error:
            raise UniversalQueryParseError(f"日期格式无效：{value}，请使用 YYYY/M/D 或 YYYY-MM-DD。") from error

    @staticmethod
    def _month(year: int, month: int) -> date:
        try:
            return date(year, month, 1)
        except ValueError as error:
            raise UniversalQueryParseError("月份格式无效，请使用 YYYY/M。") from error

    @classmethod
    def _month_end(cls, year: int, month: int) -> date:
        start = cls._month(year, month)
        following = date(start.year + 1, 1, 1) if start.month == 12 else date(start.year, start.month + 1, 1)
        return date.fromordinal(following.toordinal() - 1)
