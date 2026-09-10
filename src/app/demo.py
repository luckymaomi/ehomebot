from __future__ import annotations

import uuid
from pathlib import Path

from ai.agent.service import AIService
from ai.providers.fake import FakeAIProvider
from app.application import build_application
from app.config.loader import load_config
from channels.fake import CallbackInboundSource, CallbackOutboundSender
from core.contracts import Actor, CanonicalMessage, ConversationKey


def run_demo(settings_path: Path | None, home_path: Path) -> int:
    config = load_config(settings_path, home=home_path)
    inbound = CallbackInboundSource()
    sender = CallbackOutboundSender()
    ai = AIService(
        config.models,
        {config.active_model: FakeAIProvider("演示回复")},
        execution_mode=config.runtime.ai_execution_mode,
    )
    application = build_application(config, inbound_source=inbound, sender=sender, ai=ai)
    try:
        application.start()
        key = ConversationKey("personal", "demo")
        result = inbound.publish(
            CanonicalMessage(
                message_id=f"demo-{uuid.uuid4().hex}",
                conversation=key,
                actor=Actor("demo", "演示用户"),
                direction="outbound",
                origin="operator",
                text="菜单",
            )
        )
        print(result.as_dict())
        print(f"已生成投递：{len(sender.requests)} 条")
    finally:
        application.close()
    return 0
