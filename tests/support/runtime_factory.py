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
from core.contracts import ConversationKey, InboundMessage
from core.runtime import BotRuntime
from policy.config import PolicyConfig


def make_message(message_id: str, conversation: ConversationKey, text: str, *, sender: str = "u1", mentioned: bool = False):
    return InboundMessage(message_id, conversation, sender, sender, text, mentioned_bot=mentioned, sent_at=datetime.now(timezone.utc))


def make_runtime(testcase, *, ai_response: str = "AI 回复", phrase_provider=None, **policy_options):
    temp = tempfile.TemporaryDirectory()
    testcase.addCleanup(temp.cleanup)
    config = AppConfig(
        runtime=RuntimeSettings(database_path=Path(temp.name) / "runtime.db"),
        policy=PolicyConfig(**policy_options),
        models=ModelCatalog(definitions={}, active_model="fake"),
    )
    fake = FakeAIProvider(ai_response)
    ai = AIService(config.models, {"fake": fake})
    sender = CallbackOutboundSender()
    runtime = BotRuntime(config, ai=ai, sender=sender, phrase_provider=phrase_provider)
    testcase.addCleanup(runtime.close)
    return runtime, fake, sender
