from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock

from core.contracts import ConversationKey, HistoryMessage


class InMemoryHistoryProvider:
    def __init__(self, messages=None):
        self._messages = list(messages or [])
        self._lock = RLock()

    def add(self, message):
        with self._lock:
            if not any(item.message_id == message.message_id and item.conversation == message.conversation for item in self._messages):
                self._messages.append(message)

    @property
    def conversations(self):
        return tuple({item.conversation for item in self._messages})

    def load_recent(self, conversation, limit=30):
        if int(limit) <= 0:
            return ()
        with self._lock:
            values = [item for item in self._messages if item.conversation == conversation]
            return tuple(values[-int(limit):])

    def load_range(self, conversation, start, end):
        with self._lock:
            return tuple(item for item in self._messages if item.conversation == conversation and start <= item.sent_at < end)


class CompositeHistoryProvider:
    def __init__(self, *providers):
        self.providers = tuple(provider for provider in providers if provider is not None)

    @property
    def conversations(self):
        result = set()
        for provider in self.providers:
            result.update(getattr(provider, "conversations", ()))
        return tuple(result)

    def add(self, message):
        for provider in self.providers:
            add = getattr(provider, "add", None)
            if add:
                add(message)

    def _merge(self, values):
        unique = {}
        for item in sorted(values, key=lambda value: value.sent_at):
            unique.setdefault((item.conversation, item.message_id), item)
        return tuple(unique.values())

    def load_recent(self, conversation, limit=30):
        if int(limit) <= 0:
            return ()
        values = []
        for provider in self.providers:
            values.extend(provider.load_recent(conversation, limit))
        return self._merge(values)[-int(limit):]

    def load_range(self, conversation, start, end):
        values = []
        for provider in self.providers:
            values.extend(provider.load_range(conversation, start, end))
        return self._merge(values)


class NdjsonHistoryProvider:
    def __init__(self, root):
        self.root = Path(root)

    def _iter(self):
        for path in self.root.rglob("*.ndjson"):
            try:
                for line in path.read_text(encoding="utf-8").splitlines():
                    if line.strip():
                        yield json.loads(line)
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue

    @property
    def conversations(self):
        result = set()
        for row in self._iter():
            try:
                result.add(ConversationKey(str(row.get("conversation_type")), str(row.get("conversation_id"))))
            except ValueError:
                continue
        return tuple(result)

    @staticmethod
    def _convert(row):
        sent_at = datetime.fromisoformat(str(row.get("sent_at", "")).replace("Z", "+00:00"))
        if sent_at.tzinfo is None:
            sent_at = sent_at.replace(tzinfo=timezone.utc)
        return HistoryMessage(ConversationKey(str(row.get("conversation_type", "personal")), str(row.get("conversation_id", ""))), str(row.get("message_id", "")), str(row.get("sender_id", "")), str(row.get("sender_name", "")), str(row.get("text", "") or ""), sent_at, "user", str(row.get("message_type", "text")))

    def load_recent(self, conversation, limit=30):
        if int(limit) <= 0:
            return ()
        values = [self._convert(row) for row in self._iter() if str(row.get("conversation_type")) == conversation.conversation_type and str(row.get("conversation_id")) == conversation.conversation_id]
        return tuple(sorted(values, key=lambda item: item.sent_at)[-int(limit):])

    def load_range(self, conversation, start, end):
        return tuple(item for item in self.load_recent(conversation, 100000) if start <= item.sent_at < end)


class RecordHistoryProvider:
    def __init__(self, recent_loader=None, range_loader=None):
        self._recent_loader, self._range_loader = recent_loader, range_loader

    @staticmethod
    def _normalize(value, conversation):
        if isinstance(value, HistoryMessage):
            return value
        record = getattr(value, "record", value)
        return HistoryMessage(conversation, str(getattr(record, "message_id", "")), str(getattr(record, "sender_id", "")), str(getattr(record, "sender_name", "")), str(getattr(record, "text", "") or ""), getattr(record, "sent_at", datetime.now(timezone.utc)), "user", str(getattr(record, "message_type", "text")))

    @property
    def conversations(self):
        return ()

    def load_recent(self, conversation, limit=30):
        if self._recent_loader is None or int(limit) <= 0:
            return ()
        return tuple(self._normalize(value, conversation) for value in self._recent_loader(conversation, limit))[-int(limit):]

    def load_range(self, conversation, start, end):
        if self._range_loader is None:
            return ()
        return tuple(self._normalize(value, conversation) for value in self._range_loader(conversation, start, end))
