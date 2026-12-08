from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
import time
import uuid
import re

from core.contracts import ConversationKey, DeliveryEnvelope, DeliveryResult, OutboundSender
from core.errors import DeliveryError


def split_reply(text, max_chars):
    value = str(text or "").strip()
    if not value:
        return []
    max_chars = max(100, int(max_chars))
    chunks = []
    while len(value) > max_chars:
        boundary = _find_split_boundary(value, max_chars)
        chunks.append(value[:boundary])
        value = value[boundary:]
    if value:
        chunks.append(value)
    return chunks


def _find_split_boundary(value: str, max_chars: int) -> int:
    """Choose a semantic boundary while keeping every source character."""
    minimum = max_chars // 2
    paragraph = value.rfind("\n\n", 0, max_chars + 1)
    if paragraph >= minimum:
        return paragraph + 2
    newline = value.rfind("\n", 0, max_chars + 1)
    if newline >= minimum:
        return newline + 1
    sentence = max(
        (value.rfind(mark, 0, max_chars + 1) for mark in "。！？!?；;"),
        default=-1,
    )
    if sentence >= minimum:
        return sentence + 1
    whitespace = max((match.start() for match in re.finditer(r"\s", value[: max_chars + 1])), default=-1)
    if whitespace >= minimum:
        return whitespace + 1
    return max_chars


class DeliveryQueue:
    def __init__(self, database_path, *, max_attempts=3, retry_base_seconds=1.0):
        self.database_path = str(database_path)
        self.max_attempts, self.retry_base_seconds = max(1, max_attempts), max(0.0, retry_base_seconds)
        self._guard, self._locks = threading.RLock(), {}
        self._db = None
        self._open()

    def _open(self):
        parent = os.path.dirname(self.database_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._db = sqlite3.connect(self.database_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._remove_retired_scheduler_state()
        self._db.executescript("""
        CREATE TABLE IF NOT EXISTS inbound_messages(message_id TEXT PRIMARY KEY, conversation_key TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS deliveries(delivery_id TEXT PRIMARY KEY, conversation_key TEXT NOT NULL, source_message_id TEXT, text TEXT NOT NULL, chunk_index INTEGER NOT NULL, chunk_count INTEGER NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at REAL NOT NULL, remote_message_id TEXT, error TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_deliveries_ready ON deliveries(status,next_attempt_at,created_at);
        """)
        self._db.commit()
        self.recover()

    def _remove_retired_scheduler_state(self) -> None:
        """Destructively replace retired scheduler storage before opening the outbox."""
        self._db.execute("DROP TABLE IF EXISTS scheduled_triggers")
        self._db.execute("DROP TABLE IF EXISTS scheduled_tasks")
        columns = {
            str(row["name"])
            for row in self._db.execute("PRAGMA table_info(deliveries)")
        }
        if "scheduled" not in columns:
            return
        self._db.executescript("""
        DROP INDEX IF EXISTS idx_deliveries_ready;
        ALTER TABLE deliveries RENAME TO retired_deliveries;
        CREATE TABLE deliveries(delivery_id TEXT PRIMARY KEY, conversation_key TEXT NOT NULL, source_message_id TEXT, text TEXT NOT NULL, chunk_index INTEGER NOT NULL, chunk_count INTEGER NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at REAL NOT NULL, remote_message_id TEXT, error TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL);
        INSERT INTO deliveries(delivery_id,conversation_key,source_message_id,text,chunk_index,chunk_count,status,attempts,next_attempt_at,remote_message_id,error,created_at,updated_at)
        SELECT delivery_id,conversation_key,source_message_id,text,chunk_index,chunk_count,status,attempts,next_attempt_at,remote_message_id,error,created_at,updated_at
        FROM retired_deliveries WHERE scheduled=0;
        DROP TABLE retired_deliveries;
        """)

    @staticmethod
    def _key(message_id, conversation):
        return f"{conversation.value}:{message_id}"

    def claim_inbound(self, message_id, conversation):
        now = time.time()
        with self._guard:
            cursor = self._db.execute("INSERT OR IGNORE INTO inbound_messages VALUES(?,?,?,?,?)", (self._key(message_id, conversation), conversation.value, "received", now, now))
            self._db.commit()
            return cursor.rowcount == 1

    def mark_inbound(self, message_id, status, conversation=None):
        key = self._key(message_id, conversation) if conversation else str(message_id)
        with self._guard:
            result = self._db.execute("UPDATE inbound_messages SET status=?,updated_at=? WHERE message_id=?", (status, time.time(), key))
            if conversation is None and result.rowcount == 0:
                self._db.execute("UPDATE inbound_messages SET status=?,updated_at=? WHERE message_id LIKE ?", (status, time.time(), f"%:{message_id}"))
            self._db.commit()

    def enqueue(self, request: DeliveryEnvelope):
        now = time.time()
        with self._guard:
            cursor = self._db.execute("INSERT OR IGNORE INTO deliveries(delivery_id,conversation_key,source_message_id,text,chunk_index,chunk_count,status,attempts,next_attempt_at,created_at,updated_at) VALUES(?,?,?,?,?,?, 'queued',0,?,?,?)", (request.delivery_id, request.conversation.value, request.source_message_id, request.text, request.segment_index, request.segment_count, now, now, now))
            self._db.commit()
            return cursor.rowcount == 1

    def enqueue_text(self, conversation, text, *, source_message_id="", max_chars=1800):
        chunks = split_reply(text, max_chars)
        seed = source_message_id or uuid.uuid4().hex
        digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:20]
        ids = []
        for index, chunk in enumerate(chunks):
            identifier = f"{digest}:{index}"
            self.enqueue(DeliveryEnvelope(
                identifier,
                conversation,
                chunk,
                source_message_id,
                index,
                len(chunks),
            ))
            ids.append(identifier)
        return ids

    def pending(self, now=None, conversation: ConversationKey | None = None):
        current = time.time() if now is None else now
        with self._guard:
            if conversation is None:
                return list(self._db.execute("SELECT * FROM deliveries WHERE status='queued' AND next_attempt_at<=? ORDER BY conversation_key,created_at,chunk_index", (current,)))
            return list(self._db.execute(
                "SELECT * FROM deliveries WHERE status='queued' AND next_attempt_at<=? AND conversation_key=? ORDER BY created_at,chunk_index",
                (current, conversation.value),
            ))

    def backlog(self):
        """Return queued messages left by an earlier process run."""
        with self._guard:
            return list(self._db.execute(
                "SELECT * FROM deliveries WHERE status='queued' ORDER BY created_at,chunk_index"
            ))

    def clear_backlog(self) -> int:
        """Drop all queued messages left by an earlier process run."""
        with self._guard:
            result = self._db.execute("DELETE FROM deliveries WHERE status='queued'")
            self._db.commit()
            return int(result.rowcount)

    def _lock(self, key):
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def flush(self, sender: OutboundSender, *, now=None, max_items=None, conversation: ConversationKey | None = None):
        rows = self.pending(now, conversation)
        if max_items:
            rows = rows[:max_items]
        results = []
        for row in rows:
            lock = self._lock(row["conversation_key"])
            if not lock.acquire(blocking=False):
                continue
            try:
                results.append(self._deliver(sender, row))
            finally:
                lock.release()
        return results

    def _deliver(self, sender, row):
        with self._guard:
            changed = self._db.execute("UPDATE deliveries SET status='sending',attempts=attempts+1,updated_at=? WHERE delivery_id=? AND status='queued'", (time.time(), row["delivery_id"]))
            self._db.commit()
            if changed.rowcount != 1:
                return DeliveryResult("failed", row["delivery_id"], error="delivery_claim_lost")
            current = self._db.execute("SELECT * FROM deliveries WHERE delivery_id=?", (row["delivery_id"],)).fetchone()
        kind, identifier = current["conversation_key"].split(":", 1)
        request = DeliveryEnvelope(
            current["delivery_id"],
            ConversationKey(kind, identifier),
            current["text"],
            current["source_message_id"] or "",
            current["chunk_index"],
            current["chunk_count"],
        )
        attempts = int(current["attempts"])
        try:
            result = sender.send(request)
            if not isinstance(result, DeliveryResult):
                result = DeliveryResult("sent", request.delivery_id, remote_message_id=str(result or ""), attempts=attempts)
            if result.status != "sent":
                raise DeliveryError("sender_failed", result.error or "发送器返回失败", retryable=result.retryable)
            with self._guard:
                self._db.execute("UPDATE deliveries SET status='sent',remote_message_id=?,error=NULL,updated_at=? WHERE delivery_id=?", (result.remote_message_id, time.time(), request.delivery_id))
                self._db.commit()
            return DeliveryResult("sent", request.delivery_id, result.remote_message_id, attempts=attempts)
        except Exception as exc:
            terminal = not getattr(exc, "retryable", True) or attempts >= self.max_attempts
            status = "failed" if terminal else "queued"
            with self._guard:
                self._db.execute("UPDATE deliveries SET status=?,next_attempt_at=?,error=?,updated_at=? WHERE delivery_id=?", (status, time.time() + self.retry_base_seconds * (2 ** max(0, attempts - 1)), str(exc), time.time(), request.delivery_id))
                self._db.commit()
            return DeliveryResult("failed" if terminal else "retrying", request.delivery_id, error=str(exc), retryable=not terminal, attempts=attempts)

    def recover(self):
        if self._db is not None:
            self._db.execute("UPDATE deliveries SET status='queued',next_attempt_at=?,updated_at=? WHERE status='sending'", (time.time(), time.time()))
            self._db.commit()

    def list_deliveries(self):
        with self._guard:
            return [dict(row) for row in self._db.execute("SELECT * FROM deliveries ORDER BY created_at")]

    def statuses(self, delivery_ids):
        with self._guard:
            return {
                identifier: row["status"]
                for identifier in delivery_ids
                if (row := self._db.execute("SELECT status FROM deliveries WHERE delivery_id=?", (identifier,)).fetchone())
            }

    def close(self):
        with self._guard:
            if self._db is not None:
                self._db.close()
                self._db = None
