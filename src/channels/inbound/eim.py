from __future__ import annotations

import json
import subprocess
import sys
import threading
from datetime import datetime, timezone

from core.contracts import ConversationKey, InboundMessage


def message_from_msgnotice(payload, *, bot_id: str = "") -> InboundMessage:
    session_type = int(payload.get("session_type", payload.get("sessionType", 0)) or 0)
    conversation_id = str(payload.get("session_id") or payload.get("conversation_id") or payload.get("sender_id") or payload.get("senderID") or "")
    timestamp = payload.get("sent_at") or payload.get("send_time") or payload.get("sendTime")
    if isinstance(timestamp, (int, float)):
        sent_at = datetime.fromtimestamp(timestamp, timezone.utc)
    else:
        try:
            sent_at = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00")) if timestamp else datetime.now(timezone.utc)
        except ValueError:
            sent_at = datetime.now(timezone.utc)
    sender_id = str(payload.get("sender_id") or payload.get("senderID") or "")
    return InboundMessage(
        str(payload.get("message_id") or payload.get("messageID") or payload.get("messageId") or ""),
        ConversationKey("group" if session_type == 1 else "personal", conversation_id), sender_id,
        str(payload.get("sender_name") or payload.get("senderName") or ""), str(payload.get("text") or payload.get("message") or ""),
        str(payload.get("message_type") or payload.get("messageType") or "text"), sent_at=sent_at,
        mentioned_bot=bool(payload.get("mentioned_bot", payload.get("mentionedBot", False))), is_from_bot=bool(bot_id and sender_id == bot_id), metadata=dict(payload),
    )


class EimInboundSource:
    """Reads normalized MSGNOTICE events from the authorized listener process."""

    def __init__(self, script, *, python_executable=None, bot_id=""):
        self.script, self.python_executable, self.bot_id = str(script), python_executable or sys.executable, bot_id
        self.process = None
        self.handler = None
        self._thread = None

    def subscribe(self, handler):
        self.handler = handler
        self.process = subprocess.Popen([self.python_executable, self.script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self._thread = threading.Thread(target=self._read, name="ehome-inbound", daemon=True)
        self._thread.start()

    def _read(self):
        if not self.process or not self.process.stdout:
            return
        for line in self.process.stdout:
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if payload.get("event") == "inbound_message" and self.handler:
                try:
                    self.handler(message_from_msgnotice(payload, bot_id=self.bot_id))
                except ValueError:
                    continue

    def online(self) -> bool:
        return bool(self.process and self.process.poll() is None)

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
        self.process = None
