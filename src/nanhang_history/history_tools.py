from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

from .models import LOCAL_ZONE, MessageEvent, MessageKind, MessageRecord


MESSAGE_TYPES = {
    0: MessageKind.TEXT,
    1: MessageKind.IMAGE,
    3: MessageKind.VIDEO,
    4: MessageKind.FILE,
    7: MessageKind.LONG_TEXT,
    11: MessageKind.GROUP_NOTICE,
    50: MessageKind.RECALL,
    60: MessageKind.LINK,
    61: MessageKind.QUOTE,
    62: MessageKind.CALL,
    64: MessageKind.COMBINE,
    65: MessageKind.NOTICE,
}


def message_kind(message_type) -> str:
    try:
        return MESSAGE_TYPES.get(int(message_type), MessageKind.UNKNOWN).value
    except (TypeError, ValueError):
        return MessageKind.UNKNOWN.value


def payload_status(message_type) -> str:
    kind = message_kind(message_type)
    return "text" if kind in {MessageKind.TEXT.value, MessageKind.LONG_TEXT.value} else (
        "unknown" if kind == MessageKind.UNKNOWN.value else "non_text")


def event_from_dict(value: dict) -> MessageEvent:
    record = MessageRecord(
        conversation_type=str(value.get("conversation_type", "")),
        conversation_id=str(value.get("conversation_id", "")),
        conversation_title=str(value.get("conversation_title", "")),
        sender_id=str(value.get("sender_id", "")),
        sender_name=str(value.get("sender_name", "")),
        sent_at=str(value.get("sent_at", "")),
        message_id=str(value.get("message_id", "")),
        message_type=value.get("message_type", ""),
        text=str(value.get("text", "")),
    )
    status = str(value.get("payload_status") or payload_status(record.message_type))
    kind = str(value.get("message_kind") or message_kind(record.message_type))
    source = str(value.get("source") or "cloud")
    tags = tuple(str(item) for item in value.get("tags", []) if str(item))
    return MessageEvent(record=record, payload_status=status, message_kind=kind, source=source, tags=tags)


def iter_events(root: Path) -> Iterable[MessageEvent]:
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"找不到导出目录：{root}")
    paths = sorted(path for category in ("个人", "群聊") for path in (root / category).glob("*.ndjson"))
    for path in paths:
        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"无法读取 {path} 第 {line_number} 行：JSON 无效") from exc
                if not isinstance(value, dict):
                    raise ValueError(f"无法读取 {path} 第 {line_number} 行：记录不是对象")
                yield event_from_dict(value)


def _in_range(sent_at: str, start: str | None, end: str | None) -> bool:
    try:
        value = datetime.fromisoformat(sent_at)
        if start:
            start_value = datetime.fromisoformat(start)
            if start_value.tzinfo is None:
                start_value = start_value.replace(tzinfo=LOCAL_ZONE)
        else:
            start_value = None
        if end:
            end_value = datetime.fromisoformat(end)
            if end_value.tzinfo is None:
                end_value = end_value.replace(tzinfo=LOCAL_ZONE)
                if len(end.strip()) <= 10:
                    end_value += timedelta(days=1)
        else:
            end_value = None
    except ValueError:
        return False
    if start_value and value < start_value:
        return False
    if end_value and value >= end_value:
        return False
    return True


def search_events(root: Path, *, text: str = "", regex: str = "", conversation_id: str = "",
                  sender_id: str = "", message_type: str = "", message_kind_filter: str = "",
                  start: str | None = None,
                  end: str | None = None, offset: int = 0, limit: int | None = None) -> list[MessageEvent]:
    if offset < 0:
        raise ValueError("offset 必须大于或等于 0")
    if limit is not None and limit < 1:
        raise ValueError("limit 必须大于 0")
    pattern = re.compile(regex) if regex else None
    result = []
    matched = 0
    for event in iter_events(root):
        record = event.record
        if conversation_id and record.conversation_id != conversation_id:
            continue
        if sender_id and record.sender_id != sender_id:
            continue
        if message_type and str(record.message_type) != message_type:
            continue
        if message_kind_filter and event.message_kind != message_kind_filter:
            continue
        if not _in_range(record.sent_at, start, end):
            continue
        if text and text not in record.text:
            continue
        if pattern and not pattern.search(record.text):
            continue
        if matched < offset:
            matched += 1
            continue
        result.append(event)
        if limit is not None and len(result) >= limit:
            break
    return result


def sessions(root: Path) -> list[dict]:
    values: dict[tuple[str, str], dict] = {}
    counts = Counter()
    for event in iter_events(root):
        record = event.record
        key = (record.conversation_type, record.conversation_id)
        values.setdefault(key, {"conversation_type": record.conversation_type,
                                "conversation_id": record.conversation_id,
                                "conversation_title": record.conversation_title,
                                "messages": 0})
        counts[key] += 1
    for key, value in values.items():
        value["messages"] = counts[key]
    return sorted(values.values(), key=lambda item: (item["conversation_type"], item["conversation_title"], item["conversation_id"]))


def statistics(root: Path) -> dict:
    message_types = Counter()
    conversations = Counter()
    senders = Counter()
    days = Counter()
    total = 0
    for event in iter_events(root):
        record = event.record
        total += 1
        message_types[str(record.message_type)] += 1
        conversations[f"{record.conversation_type}:{record.conversation_id}"] += 1
        senders[record.sender_id] += 1
        days[record.sent_at[:10]] += 1
    return {"schema_version": "1.0", "messages": total,
            "message_types": dict(sorted(message_types.items())),
            "conversations": dict(sorted(conversations.items())),
            "senders": dict(sorted(senders.items())), "days": dict(sorted(days.items()))}


def load_rules(path: Path | None) -> list[dict]:
    if path is None:
        return []
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取规则文件：{path}") from exc
    if not isinstance(payload, dict) or str(payload.get("schema_version", "")) != "1.0":
        raise ValueError("规则文件 schema_version 必须为 1.0")
    rules = payload.get("rules")
    if not isinstance(rules, list):
        raise ValueError("规则文件缺少 rules 数组")
    validated = []
    for index, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise ValueError(f"规则 {index + 1} 必须是对象")
        for field in ("conversation_ids", "sender_ids", "message_types", "contains", "tags"):
            if field in rule and not isinstance(rule[field], list):
                raise ValueError(f"规则 {index + 1} 的 {field} 必须是数组")
        pattern = str(rule.get("regex", ""))
        if pattern:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"规则 {index + 1} 的 regex 无效") from exc
        start = rule.get("start")
        end = rule.get("end")
        for field, value in (("start", start), ("end", end)):
            if value:
                try:
                    datetime.fromisoformat(str(value))
                except ValueError as exc:
                    raise ValueError(f"规则 {index + 1} 的 {field} 必须是 ISO-8601 时间") from exc
        if start and end and datetime.fromisoformat(str(start)) > datetime.fromisoformat(str(end)):
            raise ValueError(f"规则 {index + 1} 的 start 不能晚于 end")
        validated.append(rule)
    return validated


def matching_tags(event: MessageEvent, rules: list[dict]) -> tuple[str, ...]:
    record = event.record
    tags: list[str] = []
    for rule in rules:
        conversations = {str(item) for item in rule.get("conversation_ids", [])}
        senders = {str(item) for item in rule.get("sender_ids", [])}
        types = {str(item) for item in rule.get("message_types", [])}
        if conversations and record.conversation_id not in conversations:
            continue
        if senders and record.sender_id not in senders:
            continue
        if types and str(record.message_type) not in types:
            continue
        if (rule.get("start") or rule.get("end")) and not _in_range(
                record.sent_at, str(rule.get("start")) if rule.get("start") else None,
                str(rule.get("end")) if rule.get("end") else None):
            continue
        contains = [str(item) for item in rule.get("contains", [])]
        if contains and not all(item in record.text for item in contains):
            continue
        pattern = str(rule.get("regex", ""))
        if pattern and not re.search(pattern, record.text):
            continue
        tags.extend(str(item) for item in rule.get("tags", []) if str(item))
    return tuple(dict.fromkeys(tags))


def derive(root: Path, output: Path, rules_path: Path | None = None, chunk_size: int = 20) -> dict:
    if chunk_size < 1:
        raise ValueError("chunk_size 必须大于 0")
    rules = load_rules(rules_path)
    events = []
    for event in iter_events(root):
        tags = matching_tags(event, rules)
        events.append(MessageEvent(record=event.record, payload_status=event.payload_status,
                                   message_kind=event.message_kind, source=event.source, tags=tags))
    output = Path(output)
    derived = output / "derived"
    derived.mkdir(parents=True, exist_ok=True)
    messages_path = derived / "messages.ndjson"
    chunks_path = derived / "chunks.ndjson"
    with messages_path.open("w", encoding="utf-8", newline="\n") as messages, chunks_path.open("w", encoding="utf-8", newline="\n") as chunks:
        grouped: dict[tuple[str, str], list[MessageEvent]] = defaultdict(list)
        for event in events:
            messages.write(json.dumps(event.as_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")
            key = (event.record.conversation_type, event.record.conversation_id)
            grouped[key].append(event)
        for key, records in grouped.items():
            for offset in range(0, len(records), chunk_size):
                batch = records[offset:offset + chunk_size]
                chunks.write(json.dumps({"schema_version": "1.0", "conversation_type": key[0],
                    "conversation_id": key[1], "conversation_title": batch[0].record.conversation_title,
                    "start_at": batch[0].record.sent_at,
                    "end_at": batch[-1].record.sent_at, "message_ids": [item.record.message_id for item in batch],
                    "message_count": len(batch),
                    "message_kinds": sorted({item.message_kind for item in batch}),
                    "tags": sorted({tag for item in batch for tag in item.tags}),
                    "text": "\n".join(f"{item.record.sender_name or item.record.sender_id}: {item.record.text}" for item in batch)},
                    ensure_ascii=False, separators=(",", ":")) + "\n")
    stats = statistics(root)
    stats_path = derived / "stats.json"
    stats_path.write_text(json.dumps(stats, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    return {"schema_version": "1.0", "messages": len(events), "messages_file": str(messages_path),
            "chunks_file": str(chunks_path), "stats_file": str(stats_path)}
