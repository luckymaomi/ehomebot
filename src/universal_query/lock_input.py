from __future__ import annotations

from datetime import date
from dataclasses import dataclass
import re
import unicodedata

from .client import UniversalQueryError
from .lock_dates import extract_lock_dates
from .roster import CrewRoster


_TRIGGER = re.compile(
    r"^(?:(?:请|麻烦|劳驾|帮我|帮忙|给我)\s*)*(?:(?:给|把|替|为)(?P<before>.+?))?"
    r"(?:锁班|锁)(?:一下|成|为)?\s*[:：/／]?\s*"
)
_SEPARATORS = " \t\r\n，,。.;；:：、!！?？()（）[]【】\"'“”‘’"
_FIELD_NAMES = r"(?:姓名|人员|员工|类型|假别|假种|锁班类型|日期范围|日期|时间范围|时间|起止日期)"
_FIELD_START = re.compile(rf"[，,;；。\r\n][ \t]*(?={_FIELD_NAMES}\s*[:：])")
_REMARK = re.compile(r"(?:备注|原因)(?:\s*[:：]\s*|\s+)")
_LEADING = re.compile(
    rf"^(?:{_FIELD_NAMES}\s*[:：]?|请帮我给|帮我给|请给|给我|帮我|帮忙|麻烦|劳驾|"
    r"请|给|替|把|将|为|安排成|安排为|安排|改成|改为|锁成|锁为|一下|一个|个|一段|一次|从|自|在|这段时间|这几天|期间|的)\s*"
)
_TRAILING = re.compile(r"(?:谢谢啦|谢谢|可以吗|就行|即可|一下|这段时间|这几天|期间|之间|给|为|的|吧|哈|从|自|在)$")


def clean_lock_fragment(text: str) -> str:
    """Remove field labels, punctuation and edge phrases without rewriting a type."""
    value = text.strip(_SEPARATORS)
    while value:
        cleaned = _LEADING.sub("", value).strip(_SEPARATORS)
        cleaned = _TRAILING.sub("", cleaned).strip(_SEPARATORS)
        if cleaned == value:
            break
        value = cleaned
    return value


def _extract_remark(body: str) -> tuple[str, str]:
    match = _REMARK.search(body)
    if match is None:
        return body, ""
    following = body[match.end():]
    boundary = _FIELD_START.search(following)
    if boundary is None:
        return body[:match.start()], following.strip()
    # A labelled field can follow the remark, so notes can precede the request.
    return body[:match.start()] + " " + following[boundary.end():], following[:boundary.start()].strip()


def lock_body(text: str) -> str | None:
    value = text.strip()
    match = _TRIGGER.match(value)
    return ((match["before"] or "") + " " + value[match.end():]).strip() if match else None


@dataclass(frozen=True, slots=True)
class LockInput:
    staff_name: str
    staff_number: str
    type_label: str
    start_date: str
    end_date: str
    remark: str


def parse_lock_input(body: str, *, roster: CrewRoster, today: date) -> LockInput:
    content, remark = _extract_remark(body.strip())
    content = unicodedata.normalize("NFKC", content)
    name, staff_number, remaining = roster.match_name(content)
    start, end, before, after = extract_lock_dates(remaining, today=today)
    type_label = " ".join(part for part in (clean_lock_fragment(before), clean_lock_fragment(after)) if part)
    if not type_label:
        raise UniversalQueryError("缺少锁班类型，例如公休、育儿或疗养。")
    if len(remark) > 60:
        raise UniversalQueryError("锁班备注最多 60 个字符。")
    return LockInput(name, staff_number, type_label, start, end, remark)
