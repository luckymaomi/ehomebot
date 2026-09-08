from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from core.contracts import ConversationKey
from history.contracts import HistoryCollection, HistoryReadProgress


def collect_history_records(
    provider,
    conversation: ConversationKey,
    *,
    start: datetime | None,
    end: datetime | None,
    limit: int = 100,
    sender_id: str = "",
    sender_name: str = "",
    exclude_message_ids: set[str] | None = None,
    cancel_event=None,
    on_page: Callable[[HistoryReadProgress], None] | None = None,
) -> HistoryCollection:
    """Read and deduplicate every cloud page in one explicit range."""
    skipped = {str(value) for value in (exclude_message_ids or set()) if str(value)}
    before_time = 0
    boundary: tuple[str, ...] = ()
    seen: set[str] = set()
    records = []
    pages = 0
    index_count = 0
    missing_details = 0
    server_end: bool | None = None
    while True:
        if cancel_event is not None and cancel_event.is_set():
            raise InterruptedError("历史查询已取消")
        page = provider.query(
            conversation,
            start=start,
            end=end,
            limit=min(100, max(1, int(limit))),
            before_time=before_time,
            boundary_message_ids=boundary,
            sender_id=sender_id,
            sender_name=sender_name,
            stop=cancel_event,
        )
        pages += 1
        index_count += page.index_count
        missing_details += page.missing_details
        for record in page.records:
            if record.message_id in skipped or record.message_id in seen:
                continue
            seen.add(record.message_id)
            records.append(record)
        if on_page is not None:
            page_records = tuple(page.records)
            on_page(HistoryReadProgress(
                page_number=pages,
                page_records=len(page_records),
                collected_records=len(records),
                earliest=min((item.sent_at for item in page_records), default=None),
                latest=max((item.sent_at for item in page_records), default=None),
            ))
        if not page.has_more:
            server_end = page.server_end
            return HistoryCollection(
                tuple(sorted(records, key=lambda item: (item.sent_at, item.message_id))),
                pages,
                index_count,
                missing_details,
                server_end,
            )
        next_before = int(page.continuation_args["before_time"])
        next_boundary = tuple(str(value) for value in page.continuation_args["boundary_message_ids"])
        if next_before == before_time and set(next_boundary) == set(boundary):
            raise RuntimeError("历史查询分页没有进展")
        before_time, boundary = next_before, next_boundary
