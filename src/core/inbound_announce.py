from __future__ import annotations

import asyncio
import subprocess
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, Queue

from core.contracts import CanonicalMessage
from core.inbound_announce_filter import AnnounceDecision, classify_inbound_announce

INBOUND_TTS_SCOPES = frozenset({"personal", "personal_and_group", "allowlist"})
DEFAULT_INBOUND_TTS_VOICE = "zh-CN-YunxiNeural"
SpeakFn = Callable[[str, str], None]


@dataclass(frozen=True, slots=True)
class InboundAnnounceSettings:
    enabled: bool = True
    scope: str = "personal"
    voice: str = DEFAULT_INBOUND_TTS_VOICE

    def __post_init__(self) -> None:
        scope = str(self.scope or "").strip()
        if scope not in INBOUND_TTS_SCOPES:
            raise ValueError("inbound_tts.scope 只能是 personal、personal_and_group 或 allowlist")
        voice = str(self.voice or "").strip()
        if not voice:
            raise ValueError("inbound_tts.voice 不能为空")
        object.__setattr__(self, "scope", scope)
        object.__setattr__(self, "voice", voice)


def build_inbound_utterance(
    message: CanonicalMessage,
    decision: AnnounceDecision | None = None,
    *,
    self_user_id: str = "",
) -> str | None:
    verdict = decision or classify_inbound_announce(message, self_user_id=self_user_id)
    if verdict.mode == "skip":
        return None
    sender = message.actor.display_name.strip() or message.actor.actor_id or "某人"
    if verdict.mode == "kind":
        return f"{sender}发来{verdict.kind_label}"
    return f"{sender}说：{verdict.speak_text}"


def speak_with_edge_tts(utterance: str, voice: str) -> None:
    import edge_tts

    output = Path(tempfile.gettempdir()) / "ehomebot_inbound_tts.mp3"

    async def _synthesize() -> None:
        communicate = edge_tts.Communicate(utterance, voice)
        await communicate.save(str(output))

    asyncio.run(_synthesize())
    _play_mp3(output)


def _play_mp3(path: Path) -> None:
    ps = f"""
Add-Type -AssemblyName presentationCore
$player = New-Object System.Windows.Media.MediaPlayer
$player.Open([Uri]::new((Resolve-Path -LiteralPath '{path.as_posix()}')))
$player.Play()
while ($player.NaturalDuration.HasTimeSpan -eq $false) {{ Start-Sleep -Milliseconds 50 }}
$ms = [int]($player.NaturalDuration.TimeSpan.TotalMilliseconds + 200)
Start-Sleep -Milliseconds $ms
$player.Stop()
$player.Close()
"""
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip() or f"exit={completed.returncode}"
        raise RuntimeError(f"inbound TTS 播放失败: {detail}")


class InboundAnnouncer:
    """Queue local speech for inbound remote messages without blocking Runtime."""

    def __init__(
        self,
        settings: InboundAnnounceSettings,
        *,
        self_user_id: str = "",
        speak: SpeakFn | None = None,
        on_error: Callable[[str, Exception], None] | None = None,
    ):
        self.settings = settings
        self.self_user_id = str(self_user_id or "").strip()
        self._speak = speak or speak_with_edge_tts
        self._on_error = on_error
        self._queue: Queue[tuple[str, str] | None] = Queue()
        self._closed = False
        self._worker: threading.Thread | None = None
        if settings.enabled:
            self._worker = threading.Thread(target=self._run, name="inbound-tts", daemon=True)
            self._worker.start()

    def should_announce(self, message: CanonicalMessage, *, is_allowlisted: bool) -> bool:
        if not self.settings.enabled or self._closed:
            return False
        if message.origin != "remote" or message.direction != "inbound":
            return False
        if classify_inbound_announce(message, self_user_id=self.self_user_id).mode == "skip":
            return False
        scope = self.settings.scope
        conversation_type = message.conversation.conversation_type
        if scope == "personal":
            return conversation_type == "personal"
        if scope == "personal_and_group":
            return conversation_type in {"personal", "group"}
        return bool(is_allowlisted)

    def consider(self, message: CanonicalMessage, *, is_allowlisted: bool) -> bool:
        if not self.settings.enabled or self._closed:
            return False
        if message.origin != "remote" or message.direction != "inbound":
            return False
        scope = self.settings.scope
        conversation_type = message.conversation.conversation_type
        if scope == "personal" and conversation_type != "personal":
            return False
        if scope == "personal_and_group" and conversation_type not in {"personal", "group"}:
            return False
        if scope == "allowlist" and not is_allowlisted:
            return False
        decision = classify_inbound_announce(message, self_user_id=self.self_user_id)
        utterance = build_inbound_utterance(message, decision, self_user_id=self.self_user_id)
        if not utterance:
            return False
        self._queue.put((utterance, self.settings.voice))
        return True

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._worker is not None:
            self._queue.put(None)
            self._worker.join(timeout=30)
            self._worker = None

    def _run(self) -> None:
        while True:
            try:
                item = self._queue.get(timeout=0.2)
            except Empty:
                if self._closed:
                    return
                continue
            if item is None:
                return
            utterance, voice = item
            try:
                self._speak(utterance, voice)
            except Exception as exc:
                if self._on_error is not None:
                    self._on_error(utterance, exc)
