from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import uuid
from typing import Any, Literal, Mapping, Protocol, Sequence

ConversationType = Literal["personal", "group"]
MessageDirection = Literal["inbound", "outbound"]
MessageOrigin = Literal["remote", "operator", "automation"]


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
class Attachment:
    kind: Literal["image", "file", "video", "audio", "unknown"]
    name: str = ""
    uri: str = ""
    mime_type: str = ""
    size: int | None = None


@dataclass(frozen=True, slots=True)
class MessageEvent:
    message_id: str
    conversation: ConversationKey
    sender_id: str
    direction: MessageDirection
    origin: MessageOrigin
    sender_name: str = ""
    text: str = ""
    message_type: str = "text"
    attachments: tuple[Attachment, ...] = ()
    sent_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    mentioned_bot: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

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
class HistoryMessage:
    conversation: ConversationKey
    message_id: str
    sender_id: str
    sender_name: str
    text: str
    sent_at: datetime
    role: Literal["user", "assistant", "system"] = "user"
    message_type: str = "text"
    attachments: tuple[Attachment, ...] = ()


@dataclass(frozen=True, slots=True)
class AIRequest:
    conversation: ConversationKey
    input_message: MessageEvent | None
    prompt: str
    history: tuple[HistoryMessage, ...] = ()
    model: str = ""
    attachments: tuple[Attachment, ...] = ()
    purpose: Literal["reply", "summary", "work"] = "reply"
    tools: tuple[dict[str, Any], ...] = ()
    tool_replay: tuple["ToolExchange", ...] = ()
    skill_index: tuple[dict[str, Any], ...] = ()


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
class ToolCall:
    """A model-requested capability invocation."""
    call_id: str
    name: str
    arguments: str


@dataclass(frozen=True, slots=True)
class ToolTrace:
    """A settled capability result returned to the model loop."""
    call_id: str
    name: str
    arguments: str
    output: str
    ok: bool


@dataclass(frozen=True, slots=True)
class ToolExchange:
    """One assistant tool-call batch and its settled tool results."""

    calls: tuple[ToolCall, ...]
    results: tuple[ToolTrace, ...]
    assistant_text: str = ""


@dataclass(frozen=True, slots=True)
class AIResponse:
    text: str
    model: str = ""
    provider: str = ""
    attachments: tuple[Attachment, ...] = ()
    usage: dict[str, int] = field(default_factory=dict)
    tool_calls: tuple[ToolCall, ...] = ()
    tool_trace: tuple[ToolTrace, ...] = ()


@dataclass(frozen=True, slots=True)
class ReplyRequest:
    delivery_id: str
    conversation: ConversationKey
    text: str
    source_message_id: str = ""
    chunk_index: int = 0
    chunk_count: int = 1
    scheduled: bool = False
    attachments: tuple[Attachment, ...] = ()


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    status: Literal["sent", "failed", "retrying"]
    delivery_id: str
    remote_message_id: str = ""
    error: str = ""
    retryable: bool = False
    attempts: int = 0


class HistoryProvider(Protocol):
    def load_recent(self, conversation: ConversationKey, limit: int = 30) -> Sequence[HistoryMessage]: ...
    def load_range(self, conversation: ConversationKey, start: datetime, end: datetime) -> Sequence[HistoryMessage]: ...


class AIProvider(Protocol):
    name: str
    def generate(self, request: AIRequest, *, timeout: float | None = None) -> AIResponse: ...


class OutboundSender(Protocol):
    def send(self, request: ReplyRequest) -> DeliveryResult: ...
