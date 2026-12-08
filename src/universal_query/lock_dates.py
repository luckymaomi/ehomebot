"""锁班口语日期：只接受能唯一落到实际日历的连续日期段。"""
from __future__ import annotations

from datetime import date
import re

from .client import UniversalQueryError


_TOKEN = r"(?:\d{4}\s*[年/.-]\s*)?\d{1,2}\s*[月/.-]\s*\d{1,2}\s*(?:日|号)?"
_BOUND_TOKEN = rf"(?<![\d/.]){_TOKEN}(?!\d)"
_RANGE = re.compile(rf"(?P<start>{_BOUND_TOKEN})\s*(?:到|至|[-~～—–])\s*(?P<end>{_TOKEN}|\d{{1,2}}\s*(?:日|号)?)(?!\d)")
_SINGLE = re.compile(_BOUND_TOKEN)
_PARTS = re.compile(r"(?:(\d{4})\s*[年/.-]\s*)?(\d{1,2})\s*[月/.-]\s*(\d{1,2})\s*(?:日|号)?")


def _parse(value: str, *, year: int, month: int | None = None) -> date:
    match = _PARTS.fullmatch(value.strip())
    try:
        if match:
            return date(int(match[1] or year), int(match[2]), int(match[3]))
        if month is not None:
            return date(year, month, int(re.sub(r"[日号\s]", "", value)))
    except ValueError as exc:
        raise UniversalQueryError(f"日期无效：{value.strip()}。") from exc
    raise UniversalQueryError("日期无法识别，请写成 12/7-12/9、12月7日到9日或完整年月日。")


def extract_lock_dates(text: str, *, today: date) -> tuple[str, str, str, str]:
    match = _RANGE.search(text)
    if match:
        start = _parse(match["start"], year=today.year)
        end = _parse(match["end"], year=start.year, month=start.month)
    else:
        match = _SINGLE.search(text)
        if match is None:
            raise UniversalQueryError("缺少可识别的锁班日期，例如 12/7-12/9。")
        if re.match(r"\s*(?:到|至|[-~～—–])", text[match.end():]):
            raise UniversalQueryError("锁班日期缺少结束日期。")
        start = end = _parse(match[0], year=today.year)
    if end < start:
        raise UniversalQueryError("结束日期早于开始日期；跨年请明确写出两端年份。")
    before, after = text[:match.start()].strip(), text[match.end():].strip()
    if _SINGLE.search(before) or _SINGLE.search(after):
        raise UniversalQueryError("一次请填写一个连续日期段，其他日期请另发锁班请求。")
    return start.isoformat(), end.isoformat(), before, after
