from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import uuid
from typing import Any, Literal, Mapping, Protocol

ConversationType = Literal["personal", "group"]
MessageDirection = Literal["inbound", "outbound"]
MessageOrigin = Literal["remote", "operator", "automation"]
DeliveryCategory = Literal["reply", "mirror", "progress", "control", "entertainment"]


@dataclass(frozen=True, slots=True)
class ConversationKey:
    """Stable identity shared by one personal or group conversation."""
    conversation_type: ConversationType
    conversation_id: str

    def __post_init__(self):
        if self.conversation_type not in {"personal", "group"}:
            raise ValueError("conversation_type must be personal or group")
        if not str(self.conversation_id).strip():
            raise ValueError("conversation_id must not be empty")

    @property
    def value(self) -> str:
        return f"{self.conversation_type}:{self.conversation_id}"


@dataclass(frozen=True, slots=True)
class Actor:
    actor_id: str
    display_name: str = ""

    def __post_init__(self):
        if not str(self.actor_id).strip():
            raise ValueError("actor_id must not be empty")


@dataclass(frozen=True, slots=True)
class Attachment:
    kind: Literal["image", "file", "video", "audio", "unknown"]
    name: str = ""
    uri: str = ""
    mime_type: str = ""
    size: int | None = None


@dataclass(frozen=True, slots=True)
class CanonicalMessage:
    message_id: str
    conversation: ConversationKey
    actor: Actor
    direction: MessageDirection
    origin: MessageOrigin
    text: str = ""
    message_type: str = "text"
    attachments: tuple[Attachment, ...] = ()
    sent_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    mentioned_bot: bool = False

    def __post_init__(self):
        if not str(self.message_id).strip():
            raise ValueError("message_id must not be empty")
        if self.direction not in {"inbound", "outbound"}:
            raise ValueError("direction must be inbound or outbound")
        if self.origin not in {"remote", "operator", "automation"}:
            raise ValueError("origin must be remote, operator or automation")
        expected_direction = "inbound" if self.origin == "remote" else "outbound"
        if self.direction != expected_direction:
            raise ValueError(f"{self.origin} messages must be {expected_direction}")


@dataclass(frozen=True, slots=True)
class RuntimeEvent:
    """唯一运行事实；日志、终端和未来宿主只投影这一条事件链。"""

    kind: str
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    conversation: ConversationKey | None = None
    message_id: str = ""
    turn_id: str = ""
    route: str = ""
    tool_name: str = ""
    tool_call_id: str = ""
    state: str = ""
    ok: bool | None = None
    text: str = ""
    detail: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)

    def as_record(self) -> dict[str, Any]:
        """Return the JSON-safe projection used by local observability."""
        record = {
            "event_id": self.event_id,
            "timestamp": self.created_at.isoformat(),
            "event": self.kind,
            "conversation": self.conversation.value if self.conversation else "",
            "message_id": self.message_id,
            "turn_id": self.turn_id,
            "route": self.route,
            "tool": self.tool_name,
            "tool_call_id": self.tool_call_id,
            "state": self.state,
            "ok": self.ok,
            "text": self.text,
            "detail": self.detail,
        }
        reserved = set(record)
        record.update({key: value for key, value in self.data.items() if key not in reserved})
        return record


class RuntimeEventSink(Protocol):
    def publish(self, event: RuntimeEvent) -> None: ...


@dataclass(frozen=True, slots=True)
class DeliveryEnvelope:
    delivery_id: str
    conversation: ConversationKey
    text: str
    source_message_id: str = ""
    segment_index: int = 0
    segment_count: int = 1
    category: DeliveryCategory = "reply"
    attachments: tuple[Attachment, ...] = ()


@dataclass(frozen=True, slots=True)
class AckReceipt:
    message_id: str
    builder_count: int
    ack_count: int
    ack_result: int
    elapsed_seconds: float


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    status: Literal["sent", "failed", "retrying"]
    delivery_id: str
    remote_message_id: str = ""
    error: str = ""
    retryable: bool = False
    attempts: int = 0


class OutboundSender(Protocol):
    def send(self, envelope: DeliveryEnvelope) -> DeliveryResult: ...
