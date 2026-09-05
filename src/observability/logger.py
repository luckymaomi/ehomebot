from __future__ import annotations

import json
import threading
from collections.abc import Callable

from core.contracts import RuntimeEvent


class EventLogger:
    """Projects canonical RuntimeEvent facts into local NDJSON observability."""

    def __init__(self, path=None, callback: Callable[[RuntimeEvent], None] | None = None):
        self.path, self.callback, self._lock = path, callback, threading.Lock()

    def publish(self, event: RuntimeEvent):
        record = event.as_record()
        record = {key: value for key, value in record.items() if key not in {"api_key", "token"}}
        if self.callback:
            self.callback(event)
        if self.path:
            with self._lock, open(self.path, "a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
