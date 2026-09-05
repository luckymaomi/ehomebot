from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.agent.service import AIService
from ai.models.catalog import ModelCatalog
from ai.providers.fake import FakeAIProvider
from app.config.schema import AppConfig, RuntimeSettings
from channels.fake import CallbackOutboundSender
from core.contracts import ConversationKey, MessageEvent
from core.runtime import BotRuntime
from features.registry import EntertainmentRegistry
from policy.config import AllowlistEntry, PolicyConfig


def make_message(
    message_id: str,
    conversation: ConversationKey,
    text: str,
    *,
    sender: str = "u1",
    mentioned: bool = False,
    origin: str = "remote",
    attachments=(),
):
    return MessageEvent(
        message_id=message_id,
        conversation=conversation,
        sender_id=sender,
        direction="inbound" if origin == "remote" else "outbound",
        origin=origin,
        sender_name=sender,
        text=text,
        mentioned_bot=mentioned,
        attachments=tuple(attachments),
        sent_at=datetime.now(timezone.utc),
    )


def make_runtime(
    testcase,
    *,
    ai_response: str = "AI 回复",
    ai_provider=None,
    entertainment=None,
    scheduler=None,
    mirror_conversation=None,
    bot_name="",
    runtime_options=None,
    event_sink=None,
    **policy_options,
):
    temp = tempfile.TemporaryDirectory()
    testcase.addCleanup(temp.cleanup)
    policy_options.setdefault("personal_allowlist", (AllowlistEntry("p"), AllowlistEntry("p1")))
    policy_options.setdefault("group_allowlist", (AllowlistEntry("g"), AllowlistEntry("g1")))
    config = AppConfig(
        runtime=RuntimeSettings(database_path=Path(temp.name) / "runtime.db", **(runtime_options or {})),
        policy=PolicyConfig(**policy_options),
        models=ModelCatalog(definitions={}, active_model="fake"),
    )
    fake = ai_provider or FakeAIProvider(ai_response)
    ai = AIService(config.models, {"fake": fake})
    sender = CallbackOutboundSender()
    runtime = BotRuntime(
        config,
        ai=ai,
        sender=sender,
        event_sink=event_sink,
        entertainment=entertainment,
        scheduler=scheduler,
        mirror_conversation=mirror_conversation,
        bot_name=bot_name,
    )
    testcase.addCleanup(runtime.close)
    return runtime, fake, sender
