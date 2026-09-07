from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from ai.contracts import AgentMessage, ToolCall
from core.contracts import ConversationKey


SCHEMA_OWNER = "agent_transcript"
SCHEMA_VERSION = 1


class TranscriptStore:
    def __init__(self, database_path: str | Path = ":memory:"):
        self._db = sqlite3.connect(str(database_path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._guard = threading.RLock()
        self._open()

    def _open(self) -> None:
        with self._guard:
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.execute("PRAGMA busy_timeout=5000")
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS schema_versions(
                    owner TEXT PRIMARY KEY,
                    version INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS conversation_transcripts(
                    conversation_key TEXT PRIMARY KEY,
                    next_ordinal INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS transcript_messages(
                    conversation_key TEXT NOT NULL,
                    ordinal INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    tool_calls_json TEXT NOT NULL,
                    tool_call_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    reasoning_content TEXT NOT NULL,
                    provider_metadata_json TEXT NOT NULL,
                    PRIMARY KEY(conversation_key, ordinal),
                    FOREIGN KEY(conversation_key)
                        REFERENCES conversation_transcripts(conversation_key) ON DELETE CASCADE
                );
                """
            )
            row = self._db.execute(
                "SELECT version FROM schema_versions WHERE owner=?",
                (SCHEMA_OWNER,),
            ).fetchone()
            if row is not None and int(row["version"]) != SCHEMA_VERSION:
                raise RuntimeError(
                    f"unsupported {SCHEMA_OWNER} schema version: {row['version']}"
                )
            self._db.execute(
                "INSERT OR IGNORE INTO schema_versions(owner,version) VALUES(?,?)",
                (SCHEMA_OWNER, SCHEMA_VERSION),
            )
            self._db.commit()

    def append(self, conversation: ConversationKey, message: AgentMessage) -> int:
        key = conversation.value
        with self._guard:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._db.execute(
                    "INSERT OR IGNORE INTO conversation_transcripts(conversation_key,next_ordinal) VALUES(?,0)",
                    (key,),
                )
                row = self._db.execute(
                    "SELECT next_ordinal FROM conversation_transcripts WHERE conversation_key=?",
                    (key,),
                ).fetchone()
                ordinal = int(row["next_ordinal"])
                self._db.execute(
                    """
                    INSERT INTO transcript_messages(
                        conversation_key,ordinal,role,content,tool_calls_json,
                        tool_call_id,tool_name,reasoning_content,provider_metadata_json
                    ) VALUES(?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        key,
                        ordinal,
                        message.role,
                        message.content,
                        json.dumps([_call_record(call) for call in message.tool_calls], ensure_ascii=False),
                        message.tool_call_id,
                        message.tool_name,
                        message.reasoning_content,
                        json.dumps(dict(message.provider_metadata), ensure_ascii=False),
                    ),
                )
                self._db.execute(
                    "UPDATE conversation_transcripts SET next_ordinal=? WHERE conversation_key=?",
                    (ordinal + 1, key),
                )
                self._db.commit()
                return ordinal
            except Exception:
                self._db.rollback()
                raise

    def load(self, conversation: ConversationKey) -> tuple[AgentMessage, ...]:
        with self._guard:
            rows = self._db.execute(
                "SELECT * FROM transcript_messages WHERE conversation_key=? ORDER BY ordinal",
                (conversation.value,),
            ).fetchall()
        return tuple(_message(row) for row in rows)

    def clear(self, conversation: ConversationKey) -> None:
        with self._guard:
            self._db.execute(
                "DELETE FROM conversation_transcripts WHERE conversation_key=?",
                (conversation.value,),
            )
            self._db.commit()

    def close(self) -> None:
        with self._guard:
            self._db.close()


def _call_record(call: ToolCall) -> dict[str, object]:
    return {
        "id": call.call_id,
        "name": call.name,
        "arguments": call.arguments,
        "provider_metadata": dict(call.provider_metadata),
    }


def _message(row: sqlite3.Row) -> AgentMessage:
    calls = tuple(
        ToolCall(
            str(item["id"]),
            str(item["name"]),
            str(item["arguments"]),
            item.get("provider_metadata") or {},
        )
        for item in json.loads(str(row["tool_calls_json"]))
    )
    return AgentMessage(
        role=str(row["role"]),
        content=str(row["content"]),
        tool_calls=calls,
        tool_call_id=str(row["tool_call_id"]),
        tool_name=str(row["tool_name"]),
        reasoning_content=str(row["reasoning_content"]),
        provider_metadata=json.loads(str(row["provider_metadata_json"])),
    )
