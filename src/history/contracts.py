from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping, Protocol

from core.contracts import ConversationKey


@dataclass(frozen=True, slots=True)
class HistoryRecord:
    conversation_type: str
    conversation_id: str
    conversation_title: str
    sender_id: str
    sender_name: str
    sent_at: datetime
    message_id: str
    message_type: int | str
    text: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "conversation_type": self.conversation_type,
            "conversation_id": self.conversation_id,
            "conversation_title": self.conversation_title,
            "sender_id": self.sender_id,
            "sender_name": self.sender_name,
            "sent_at": self.sent_at.isoformat(),
            "message_id": self.message_id,
            "message_type": self.message_type,
            "text": self.text,
        }


@dataclass(frozen=True, slots=True)
class HistoryPage:
    records: tuple[HistoryRecord, ...]
    has_more: bool
    continuation_args: Mapping[str, Any] = field(default_factory=dict)
    missing_details: int = 0
    server_end: bool | None = None
    index_count: int = 0
    min_message_time: int | None = None
    max_message_time: int | None = None


@dataclass(frozen=True, slots=True)
class HistoryReadProgress:
    """One completed server page while collecting a fixed summary range."""

    page_number: int
    page_records: int
    collected_records: int
    earliest: datetime | None
    latest: datetime | None


@dataclass(frozen=True, slots=True)
class HistoryCollection:
    """The complete, chronological evidence set used by one fixed summary."""

    records: tuple[HistoryRecord, ...]
    pages: int
    index_count: int
    missing_details: int
    server_end: bool | None

    @property
    def earliest(self) -> datetime | None:
        return self.records[0].sent_at if self.records else None

    @property
    def latest(self) -> datetime | None:
        return self.records[-1].sent_at if self.records else None


class HistoryProvider(Protocol):
    def query(
        self,
        conversation: ConversationKey,
        *,
        start: datetime | None,
        end: datetime | None,
        limit: int,
        before_time: int = 0,
        boundary_message_ids: tuple[str, ...] = (),
        sender_id: str = "",
        sender_name: str = "",
        stop=None,
    ) -> HistoryPage: ...


class EmptyHistoryProvider:
    def query(self, _conversation: ConversationKey, **_arguments) -> HistoryPage:
        return HistoryPage((), False)
