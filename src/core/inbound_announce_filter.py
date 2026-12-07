from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

from core.contracts import CanonicalMessage

AnnounceMode = Literal["skip", "text", "kind"]
AnnounceKind = Literal[
    "text",
    "image",
    "file",
    "voice",
    "video",
    "quote",
    "forward",
    "recall",
    "self",
    "non_text",
]

_KIND_LABELS = {
    "image": "图片",
    "file": "文件",
    "voice": "语音",
    "video": "视频",
    "quote": "引用消息",
    "forward": "合并转发",
    "non_text": "非文本消息",
}

_TYPE_TO_KIND = {
    "0": "text",
    "text": "text",
    "1": "image",
    "image": "image",
    "2": "voice",
    "voice": "voice",
    "audio": "voice",
    "4": "video",
    "video": "video",
    "50": "recall",
    "recall": "recall",
    "61": "quote",
    "quote": "quote",
    "64": "forward",
    "combined_forward": "forward",
    "forward": "forward",
}

_FILE_NAME_RE = re.compile(
    r"(?i)\.(?:jpg|jpeg|png|gif|bmp|webp|mp4|mov|avi|mkv|mp3|wav|amr|m4a|"
    r"pdf|xlsx?|docx?|pptx?|zip|rar|7z|txt|csv)"
)
_TOKENISH_RE = re.compile(r"(?i)(?:filetoken|file_token|[0-9a-f]{20,}eim\d*)")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


@dataclass(frozen=True, slots=True)
class AnnounceDecision:
    mode: AnnounceMode
    kind: AnnounceKind
    speak_text: str = ""

    @property
    def kind_label(self) -> str:
        return _KIND_LABELS.get(self.kind, "非文本消息")


def classify_inbound_announce(
    message: CanonicalMessage,
    *,
    self_user_id: str = "",
) -> AnnounceDecision:
    """Decide whether inbound TTS should speak full text, only the kind, or skip."""
    current_user = str(self_user_id or "").strip()
    sender_id = str(message.actor.actor_id or "").strip()
    if current_user and sender_id and sender_id == current_user:
        return AnnounceDecision("skip", "self")

    type_kind = _kind_from_message_type(message.message_type)
    if type_kind == "recall":
        return AnnounceDecision("skip", "recall")

    attachment_kind = _kind_from_attachments(message)
    content_kind = _kind_from_text(message.text)
    kind = attachment_kind or content_kind or type_kind or "text"

    if kind == "recall":
        return AnnounceDecision("skip", "recall")
    if kind == "text":
        text = message.text.strip()
        if not text:
            return AnnounceDecision("skip", "text")
        return AnnounceDecision("text", "text", text)
    return AnnounceDecision("kind", kind)


def kind_label(kind: AnnounceKind | str) -> str:
    return _KIND_LABELS.get(str(kind), "非文本消息")


def _kind_from_message_type(value: object) -> AnnounceKind | None:
    key = str(value or "").strip().lower()
    if not key:
        return None
    return _TYPE_TO_KIND.get(key)


def _kind_from_attachments(message: CanonicalMessage) -> AnnounceKind | None:
    if not message.attachments:
        return None
    kinds = {attachment.kind for attachment in message.attachments}
    if "image" in kinds:
        return "image"
    if "video" in kinds:
        return "video"
    if "audio" in kinds:
        return "voice"
    if "file" in kinds:
        return "file"
    return "non_text"


def _kind_from_text(text: str) -> AnnounceKind | None:
    raw = str(text or "")
    stripped = raw.strip()
    if not stripped:
        return None
    if _CONTROL_RE.search(raw):
        return _guess_media_kind(stripped) or "non_text"
    if stripped.startswith("{") and stripped.endswith("}"):
        parsed = _parse_json_object(stripped)
        if parsed is not None:
            return _kind_from_payload(parsed)
    if _looks_like_binary_or_token_blob(stripped):
        return _guess_media_kind(stripped) or "non_text"
    return None


def _parse_json_object(text: str) -> dict[str, object] | None:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _kind_from_payload(payload: dict[str, object]) -> AnnounceKind | None:
    type_value = payload.get("type")
    body = payload.get("body")
    if isinstance(body, dict):
        # Realtime file/share style: {"type":1,"body":{"fileName":"...","fileToken":"..."}}
        file_name = str(body.get("fileName") or body.get("file_name") or "")
        if file_name or body.get("fileToken") or body.get("file_token"):
            return _guess_media_kind(file_name) or "file"
        if type_value in {1, "1"}:
            return "file"
    mapped = _TYPE_TO_KIND.get(str(type_value or "").strip().lower())
    if mapped and mapped != "text":
        return mapped
    if payload.get("fileToken") or payload.get("file_token") or payload.get("fileName") or payload.get("file_name"):
        file_name = str(payload.get("fileName") or payload.get("file_name") or "")
        return _guess_media_kind(file_name) or mapped or "file"
    if "reply_text" in payload:
        return "quote"
    if "summary" in payload and "title" in payload:
        return "forward"
    return "non_text" if type_value is not None else None


def _looks_like_binary_or_token_blob(text: str) -> bool:
    if "\x00" in text:
        return True
    if _TOKENISH_RE.search(text) and _FILE_NAME_RE.search(text):
        return True
    if _FILE_NAME_RE.search(text) and not re.search(r"\s", text) and len(text) >= 24:
        return True
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
    if text and (printable / len(text)) < 0.85:
        return True
    return False


def _guess_media_kind(name: str) -> AnnounceKind | None:
    lower = name.lower()
    if re.search(r"\.(?:jpg|jpeg|png|gif|bmp|webp)", lower):
        return "image"
    if re.search(r"\.(?:mp4|mov|avi|mkv)", lower):
        return "video"
    if re.search(r"\.(?:mp3|wav|amr|m4a)", lower):
        return "voice"
    if re.search(r"\.(?:pdf|xlsx?|docx?|pptx?|zip|rar|7z|txt|csv)", lower):
        return "file"
    return None
