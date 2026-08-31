from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .models import MessageRecord


FIELDS = ("conversation_type", "conversation_id", "conversation_title", "sender_id", "sender_name",
          "sent_at", "message_id", "message_type", "text")


def write_record(stream, record: MessageRecord) -> None:
    stream.write(json.dumps(record.as_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")
    stream.flush()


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
