from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Any
from zoneinfo import ZoneInfo

LOCAL_ZONE = ZoneInfo("Asia/Shanghai")


class MessageKind(str, Enum):
    TEXT = "text"
    LONG_TEXT = "long_text"
    IMAGE = "image"
    VIDEO = "video"
    FILE = "file"
    GROUP_NOTICE = "group_notice"
    RECALL = "recall"
    LINK = "link"
    QUOTE = "quote"
    CALL = "call"
    COMBINE = "combine"
    NOTICE = "notice"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class DateRange:
    start_date: date | None
    end_date: date | None

    @classmethod
    def parse(cls, start_text: str, end_text: str) -> "DateRange":
        start_value = str(start_text or "").strip()
        end_value = str(end_text or "").strip()
        try:
            start = date.fromisoformat(start_value) if start_value else None
            end = date.fromisoformat(end_value) if end_value else None
        except (TypeError, ValueError) as exc:
            raise ValueError("日期必须使用 YYYY-MM-DD") from exc
        if start is not None and end is not None and start > end:
            raise ValueError("开始日期不能晚于结束日期")
        return cls(start, end)

    @property
    def start_ts(self) -> int | None:
        if self.start_date is None:
            return None
        return int(datetime.combine(self.start_date, time.min, LOCAL_ZONE).timestamp())

    @property
    def end_exclusive_ts(self) -> int | None:
        if self.end_date is None:
            return None
        return int(datetime.combine(self.end_date + timedelta(days=1), time.min, LOCAL_ZONE).timestamp())

    def contains(self, timestamp: int | float) -> bool:
        value = int(timestamp)
        return ((self.start_ts is None or value >= self.start_ts) and
                (self.end_exclusive_ts is None or value < self.end_exclusive_ts))


@dataclass(frozen=True)
class ConversationRef:
    conversation_type: str
    conversation_id: str
    conversation_title: str
    identity_hint: str = ""
    role_id: int = 0
    role_type: int = 0

    def __post_init__(self) -> None:
        if self.conversation_type not in {"personal", "group"}:
            raise ValueError("会话类型无效")
        if not str(self.conversation_id):
            raise ValueError("会话 ID 不能为空")

    @property
    def key(self) -> tuple[str, str]:
        return self.conversation_type, str(self.conversation_id)


@dataclass(frozen=True)
class HistoryQuery:
    source: str
    date_range: DateRange
    targets: tuple[ConversationRef, ...]

    def __post_init__(self) -> None:
        if self.source != "cloud":
            raise ValueError("当前 CLI 只支持云端历史")
        if not self.targets:
            raise ValueError("至少选择一个会话")


@dataclass(frozen=True)
class MessageRecord:
    conversation_type: str
    conversation_id: str
    conversation_title: str
    sender_id: str
    sender_name: str
    sent_at: str
    message_id: str
    message_type: int | str
    text: str

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass(frozen=True)
class MessageEvent:
    """Normalized message plus derived payload state for query/AI consumers."""

    record: MessageRecord
    payload_status: str = "text"
    message_kind: str = "unknown"
    source: str = "cloud"
    tags: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        value = self.record.as_dict()
        value["payload_status"] = self.payload_status
        value["message_kind"] = self.message_kind
        value["source"] = self.source
        if self.tags:
            value["tags"] = list(self.tags)
        return value


@dataclass(frozen=True)
class ProgressEvent:
    status: str
    message: str
    selected_sessions: int = 0
    processed_sessions: int = 0
    current: ConversationRef | None = None
    pages: int = 0
    messages: int = 0
    missing_details: int = 0
