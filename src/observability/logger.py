from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone


class EventLogger:
    def __init__(self, path=None, callback=None):
        self.path, self.callback, self._lock = path, callback, threading.Lock()

    def emit(self, event, **fields):
        safe = {key: value for key, value in fields.items() if key not in {"prompt", "api_key", "token", "text", "output"}}
        for field in ("text", "output"):
            if field in fields:
                body = str(fields[field])
                safe[f"{field}_length"] = len(body)
                safe[f"{field}_sha256"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
        record = {"timestamp": datetime.now(timezone.utc).isoformat(), "event": event, **safe}
        if self.callback:
            self.callback(record)
        if self.path:
            with self._lock, open(self.path, "a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
