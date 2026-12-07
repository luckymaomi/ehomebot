from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ai.agent.service import AIService
from ai.models.catalog import ModelCatalog, ModelDefinition
from ai.providers.fake import FakeAIProvider
from app.config.schema import AppConfig, RuntimeSettings
from channels.fake import CallbackOutboundSender
from core.contracts import Actor, CanonicalMessage, ConversationKey
from core.inbound_announce import InboundAnnounceSettings
from core.runtime import BotRuntime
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
    message_type: str = "text",
):
    return CanonicalMessage(
        message_id=message_id,
        conversation=conversation,
        actor=Actor(sender, sender),
        direction="inbound" if origin == "remote" else "outbound",
        origin=origin,
        text=text,
        message_type=message_type,
        mentioned_bot=mentioned,
        attachments=tuple(attachments),
        sent_at=datetime.now(timezone.utc),
    )


def make_runtime(
    testcase,
    *,
    ai_response: str = "AI 回复",
    ai_provider=None,
    universal_query_client=None,
    training_arrangement=None,
    crew_roster=None,
    history=None,
    history_features=None,
    mirror_conversation=None,
    bot_name="",
    bot_user_id="",
    runtime_options=None,
    event_sink=None,
    inbound_announcer=None,
    **policy_options,
):
    temp = tempfile.TemporaryDirectory()
    testcase.addCleanup(temp.cleanup)
    policy_options.setdefault("personal_allowlist", (AllowlistEntry("p"), AllowlistEntry("p1")))
    policy_options.setdefault("group_allowlist", (AllowlistEntry("g"), AllowlistEntry("g1")))
    options = dict(runtime_options or {})
    if inbound_announcer is None:
        options.setdefault("inbound_tts", InboundAnnounceSettings(enabled=False))
    config = AppConfig(
        runtime=RuntimeSettings(database_path=Path(temp.name) / "runtime.db", **options),
        policy=PolicyConfig(**policy_options),
        models=ModelCatalog(
            definitions={
                "fake": ModelDefinition(
                    "fake",
                    "fake",
                    "fake-model",
                    "https://example.invalid/chat/completions",
                ),
            },
            active_model="fake",
        ),
    )
    fake = ai_provider or FakeAIProvider(ai_response)
    ai = AIService(
        config.models,
        {"fake": fake},
        max_input_tokens=config.context_limit,
        execution_mode=config.runtime.ai_execution_mode,
    )
    sender = CallbackOutboundSender()
    runtime = BotRuntime(
        config,
        ai=ai,
        sender=sender,
        event_sink=event_sink,
        universal_query_client=universal_query_client,
        training_arrangement=training_arrangement,
        crew_roster=crew_roster,
        history=history,
        history_features=history_features,
        mirror_conversation=mirror_conversation,
        bot_name=bot_name,
        bot_user_id=bot_user_id,
        inbound_announcer=inbound_announcer,
    )
    testcase.addCleanup(runtime.close)
    return runtime, fake, sender
