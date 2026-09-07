from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections.abc import Callable
from typing import Any

from ai.tools.registry import ToolDefinition, ToolInvocationContext, ToolResult
from core.contracts import ConversationKey
from history.contracts import HistoryCollection, HistoryPage, HistoryReadProgress


class HistoryToolset:
    def __init__(self, provider, artifacts_root: str | Path, *, max_result_chars: int = 120000):
        self.provider = provider
        self.artifacts_root = Path(artifacts_root)
        self.max_result_chars = max(1000, int(max_result_chars))

    @property
    def definitions(self) -> tuple[ToolDefinition, ...]:
        return (self.query_definition, self.export_definition)

    @property
    def query_definition(self) -> ToolDefinition:
        return ToolDefinition(
            "history_query",
            "分页查询当前 E 家会话的云端漫游历史。首次不传 continuation 字段；继续查询时原样复用返回的 continuation_args。",
            _query_schema(),
            self._query,
            read_only=True,
            timeout_seconds=60.0,
        )

    @property
    def export_definition(self) -> ToolDefinition:
        schema = _query_schema()
        schema["properties"] = {
            key: value
            for key, value in schema["properties"].items()
            if key not in {"limit", "before_time", "boundary_message_ids", "skip_message_ids"}
        }
        schema["properties"].update({
            "format": {"type": "string", "enum": ["txt", "ndjson"]},
            "filename": {"type": "string", "minLength": 1, "maxLength": 120},
        })
        schema["required"] = ["format"]
        return ToolDefinition(
            "history_export",
            "把当前 E 家会话的云端漫游历史流式导出为 TXT 或九字段 NDJSON，返回 artifact 元数据而不回传全部正文。",
            schema,
            self._export,
            read_only=False,
            timeout_seconds=300.0,
        )

    def _query(self, arguments: dict[str, Any], context: ToolInvocationContext) -> ToolResult:
        criteria = _criteria(arguments)
        limit = int(arguments.get("limit", 50))
        skip_ids = {str(value) for value in arguments.get("skip_message_ids", ())}
        excluded = str(context.defaults.get("exclude_message_id") or "")
        if excluded:
            skip_ids.add(excluded)
        page = self.provider.query(
            context.conversation,
            start=criteria["start"],
            end=criteria["end"],
            limit=limit,
            before_time=int(arguments.get("before_time", 0)),
            boundary_message_ids=tuple(str(value) for value in arguments.get("boundary_message_ids", ())),
            sender_id=str(arguments.get("sender_id") or ""),
            sender_name=str(arguments.get("sender_name") or ""),
            stop=context.defaults.get("cancel_event"),
        )
        visible = [record for record in page.records if record.message_id not in skip_ids]
        rows = []
        used = 0
        for record in visible:
            row = record.as_dict()
            encoded = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
            if rows and used + len(encoded) + 1 > self.max_result_chars:
                break
            if not rows and len(encoded) > self.max_result_chars:
                raise ValueError("单条历史记录超过模型可见结果容量")
            rows.append(row)
            used += len(encoded) + 1
        emitted_ids = [str(row["message_id"]) for row in rows]
        page_truncated = len(rows) < len(visible)
        continuation = {}
        if page_truncated:
            continuation = _base_continuation(arguments, criteria)
            continuation["limit"] = limit
            continuation["before_time"] = int(arguments.get("before_time", 0))
            continuation["boundary_message_ids"] = list(arguments.get("boundary_message_ids", ()))
            continuation["skip_message_ids"] = sorted(skip_ids.union(emitted_ids))
        elif page.has_more:
            continuation = _base_continuation(arguments, criteria)
            continuation["limit"] = limit
            continuation.update(dict(page.continuation_args))
        payload = {
            "conversation": context.conversation.value,
            "range": {
                "start": criteria["start"].isoformat() if criteria["start"] else None,
                "end": criteria["end"].isoformat() if criteria["end"] else None,
            },
            "sort": "chronological",
            "count": len(rows),
            "records": rows,
            "has_more": page_truncated or page.has_more,
            "continuation_args": continuation,
            "missing_details": page.missing_details,
            "pagination": _pagination_metadata(page),
        }
        return ToolResult(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))

    def collect_records(
        self,
        conversation: ConversationKey,
        arguments: dict[str, Any] | None = None,
        *,
        exclude_message_id: str = "",
        cancel_event=None,
        on_page: Callable[[HistoryReadProgress], None] | None = None,
    ) -> HistoryCollection:
        """Read every matching server page and retain auditable collection statistics."""
        arguments = dict(arguments or {})
        criteria = _criteria(arguments)
        skip_ids = {exclude_message_id} if exclude_message_id else set()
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
            page = self.provider.query(
                conversation,
                start=criteria["start"],
                end=criteria["end"],
                limit=min(100, max(1, int(arguments.get("limit", 100)))),
                before_time=before_time,
                boundary_message_ids=boundary,
                sender_id=str(arguments.get("sender_id") or ""),
                sender_name=str(arguments.get("sender_name") or ""),
                stop=cancel_event,
            )
            pages += 1
            index_count += page.index_count
            missing_details += page.missing_details
            for record in page.records:
                if record.message_id in skip_ids or record.message_id in seen:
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
            if next_before == before_time and next_boundary == boundary:
                raise RuntimeError("历史查询分页没有进展")
            before_time, boundary = next_before, next_boundary

    def _export(self, arguments: dict[str, Any], context: ToolInvocationContext) -> ToolResult:
        criteria = _criteria(arguments)
        export_format = str(arguments["format"])
        suffix = ".ndjson" if export_format == "ndjson" else ".txt"
        requested_name = str(arguments.get("filename") or "").strip()
        filename = _safe_filename(requested_name) if requested_name else f"history-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}"
        if not filename.lower().endswith(suffix):
            filename += suffix
        self.artifacts_root.mkdir(parents=True, exist_ok=True)
        destination = (self.artifacts_root / filename).resolve()
        root = self.artifacts_root.resolve()
        if root not in destination.parents:
            raise ValueError("导出文件名超出 artifact 目录")
        if destination.exists():
            raise FileExistsError(f"导出文件已存在: {destination}")
        descriptor, temporary_name = tempfile.mkstemp(prefix=filename + ".", dir=root)
        temporary = Path(temporary_name)
        count = 0
        pages = 0
        page_metadata = []
        seen = set()
        before_time = 0
        boundary_ids: tuple[str, ...] = ()
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                while True:
                    page = self.provider.query(
                        context.conversation,
                        start=criteria["start"],
                        end=criteria["end"],
                        limit=100,
                        before_time=before_time,
                        boundary_message_ids=boundary_ids,
                        sender_id=str(arguments.get("sender_id") or ""),
                        sender_name=str(arguments.get("sender_name") or ""),
                        stop=context.defaults.get("cancel_event"),
                    )
                    pages += 1
                    page_metadata.append(_pagination_metadata(page))
                    for record in page.records:
                        if record.message_id in seen:
                            continue
                        seen.add(record.message_id)
                        if export_format == "ndjson":
                            stream.write(json.dumps(record.as_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")
                        else:
                            sender = record.sender_name or record.sender_id
                            stream.write(f"[{record.sent_at.isoformat()}] {sender}: {record.text}\n")
                        count += 1
                    if not page.has_more:
                        break
                    next_before = int(page.continuation_args["before_time"])
                    next_boundary = tuple(str(value) for value in page.continuation_args["boundary_message_ids"])
                    if next_before == before_time and set(next_boundary) == set(boundary_ids):
                        raise RuntimeError("历史导出分页没有进展")
                    before_time, boundary_ids = next_before, next_boundary
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
        finally:
            if temporary.exists():
                temporary.unlink()
        payload = {
            "artifact": {
                "path": str(destination),
                "format": export_format,
                "messages": count,
                "bytes": destination.stat().st_size,
                "pages": pages,
                "pagination": page_metadata,
            }
        }
        return ToolResult(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _query_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "days": {"type": "integer", "minimum": 1},
            "all_history": {"type": "boolean"},
            "start": {"type": "string", "format": "date-time"},
            "end": {"type": "string", "format": "date-time"},
            "sender_id": {"type": "string"},
            "sender_name": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
            "before_time": {"type": "integer", "minimum": 0},
            "boundary_message_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 100},
            "skip_message_ids": {"type": "array", "items": {"type": "string"}, "maxItems": 100},
        },
        "additionalProperties": False,
    }


def _criteria(arguments: dict[str, Any]) -> dict[str, datetime | None]:
    end = _datetime(arguments.get("end")) or datetime.now(timezone.utc)
    if arguments.get("start"):
        start = _datetime(arguments["start"])
    elif bool(arguments.get("all_history")):
        start = None
    else:
        start = end - timedelta(days=int(arguments.get("days", 3)))
    if start is not None and start >= end:
        raise ValueError("历史查询开始时间必须早于结束时间")
    return {"start": start, "end": end}


def _datetime(value: object) -> datetime | None:
    if value in {None, ""}:
        return None
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("历史查询时间必须带时区")
    return parsed


def _base_continuation(arguments: dict[str, Any], criteria: dict[str, datetime | None]) -> dict[str, Any]:
    values = {
        "start": criteria["start"].isoformat() if criteria["start"] else None,
        "end": criteria["end"].isoformat() if criteria["end"] else None,
    }
    if criteria["start"] is None:
        values["all_history"] = True
    for key in ("sender_id", "sender_name"):
        if arguments.get(key):
            values[key] = arguments[key]
    return {key: value for key, value in values.items() if value is not None}


def _safe_filename(value: str) -> str:
    forbidden = '<>:"/\\|?*'
    cleaned = "".join("_" if char in forbidden or ord(char) < 32 else char for char in value)
    return cleaned.strip().rstrip(". ") or "history"


def _pagination_metadata(page: HistoryPage) -> dict[str, object]:
    return {
        "server_end": page.server_end,
        "index_count": page.index_count,
        "min_message_time": page.min_message_time,
        "max_message_time": page.max_message_time,
        "has_more": page.has_more,
    }
