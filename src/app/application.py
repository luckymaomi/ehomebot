from __future__ import annotations

from dataclasses import dataclass, field

from ai.agent.service import AIService
from core.runtime import BotRuntime
from core.conversation import ConversationStore
from delivery.queue import DeliveryQueue
from history.providers import InMemoryHistoryProvider
from observability.logger import EventLogger
from app.lifecycle import Lifecycle, LifecycleState
from app.config.schema import AppConfig


@dataclass
class RuntimeApplication:
    runtime: BotRuntime
    inbound_source: object | None = None
    lifecycle: Lifecycle = field(default_factory=Lifecycle)

    def start(self):
        if self.inbound_source is None:
            self.lifecycle.transition(LifecycleState.WAITING_FOR_EIM)
            return
        self.lifecycle.transition(LifecycleState.STARTING)
        self.runtime.start(self.inbound_source)
        self.lifecycle.transition(LifecycleState.ONLINE if getattr(self.inbound_source, "online", lambda: True)() else LifecycleState.WAITING_FOR_EIM)

    def close(self):
        self.lifecycle.transition(LifecycleState.STOPPING)
        if self.inbound_source is not None:
            self.inbound_source.close()
        self.runtime.close()
        self.lifecycle.transition(LifecycleState.STOPPED)


def build_application(config: AppConfig, *, inbound_source=None, sender=None, history=None, ai=None, logger=None):
    history_provider = history or InMemoryHistoryProvider()
    ai_service = ai or AIService(config.models)
    delivery = DeliveryQueue(config.database_path, max_attempts=config.max_attempts, retry_base_seconds=config.retry_base_seconds)
    runtime = BotRuntime(config, history=history_provider, ai=ai_service, sender=sender, delivery=delivery, conversations=ConversationStore(), logger=logger or EventLogger())
    return RuntimeApplication(runtime, inbound_source)
