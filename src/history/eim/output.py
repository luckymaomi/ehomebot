from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from .models import ConversationRef, MessageRecord


FIELDS = ("conversation_type", "conversation_id", "conversation_title", "sender_id", "sender_name",
          "sent_at", "message_id", "message_type", "text")
CATEGORY_DIRECTORIES = {"personal": "个人", "group": "群聊"}
WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{value}" for value in range(1, 10)),
                          *(f"LPT{value}" for value in range(1, 10))}


def write_record(stream, record: MessageRecord) -> None:
    stream.write(json.dumps(record.as_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")


def safe_filename(value: str, fallback: str = "未命名会话") -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(value)).strip().rstrip(". ")
    name = re.sub(r"_+", "_", name) or fallback
    if name.upper() in WINDOWS_RESERVED_NAMES:
        name = f"_{name}"
    return name[:80].rstrip(". ") or fallback


def conversation_output_path(root: Path, conversation: ConversationRef) -> Path:
    category = CATEGORY_DIRECTORIES[conversation.conversation_type]
    title = safe_filename(conversation.conversation_title)
    conversation_id = safe_filename(str(conversation.conversation_id), "无ID")
    return Path(root) / category / f"{title}__{conversation_id}.ndjson"


def atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
            stream.write("\n")
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
