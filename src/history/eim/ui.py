from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timezone
from typing import Callable, TextIO


class EventSink:
    """Emit stable, versioned lifecycle events for scripts and agents."""

    def __init__(self, mode: str = "text", stream: TextIO | None = None, run_id: str | None = None):
        if mode not in {"text", "ndjson"}:
            raise ValueError("事件格式必须为 text 或 ndjson")
        self.mode = mode
        self.stream = stream or sys.stdout
        self.run_id = run_id or uuid.uuid4().hex

    def emit(self, event: str, stage: str, status: str, **details) -> None:
        if self.mode != "ndjson":
            return
        payload = {"schema_version": "1.0", "event": event, "stage": stage, "status": status,
                   "run_id": self.run_id, "timestamp": datetime.now(timezone.utc).isoformat()}
        payload.update(details)
        self.stream.write(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.stream.flush()


class TerminalUI:
    """Small optional Rich facade with inline directory progress."""

    def __init__(self, output_fn: Callable[[str], None] = print, *, rich: bool = True):
        self.output_fn = output_fn
        self._inline_progress = False
        self._console = None
        if rich:
            try:
                from rich.console import Console
                self._console = Console() if output_fn is print and sys.stdout.isatty() else None
            except ImportError:
                self._console = None

    @staticmethod
    def _is_directory_progress(message: str) -> bool:
        return "/" in message and "[" in message and "]" in message and ("单聊" in message or "群聊" in message)

    def __call__(self, message: str) -> None:
        if self._is_directory_progress(message):
            if self._console is not None:
                self._console.print(message, end=" ", markup=False)
            elif self.output_fn is print:
                sys.stdout.write(message + " ")
                sys.stdout.flush()
            else:
                self.output_fn(message)
            self._inline_progress = True
            return
        if self._inline_progress:
            if self._console is not None:
                self._console.print()
            elif self.output_fn is print:
                sys.stdout.write("\n")
                sys.stdout.flush()
            else:
                self.output_fn("")
            self._inline_progress = False
        if self._console is not None:
            style = None
            if "失败" in message or "未完成" in message or "停止" in message:
                style = "bold red"
            elif "完成" in message or "已检测到" in message:
                style = "green"
            self._console.print(message, style=style, markup=False)
        else:
            self.output_fn(message)
