from __future__ import annotations

from dataclasses import dataclass, field

from ai.agent.service import AIService
from core.runtime import BotRuntime
from core.conversation import ConversationStore
from delivery.queue import DeliveryQueue
from history.providers import InMemoryHistoryProvider
from observability.logger import EventLogger
from scheduler.service import Scheduler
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
        ready = getattr(self.inbound_source, "ready", lambda: getattr(self.inbound_source, "online", lambda: True)())()
        self.lifecycle.transition(LifecycleState.ONLINE if ready else LifecycleState.WAITING_FOR_EIM)

    def refresh(self):
        """Synchronize the displayed lifecycle with the channel adapter."""
        if self.inbound_source is None:
            return self.lifecycle.state
        online = getattr(self.inbound_source, "online", lambda: True)()
        ready = getattr(self.inbound_source, "ready", lambda: online)()
        if ready:
            self.lifecycle.transition(LifecycleState.ONLINE)
        elif not online:
            self.lifecycle.transition(LifecycleState.DISCONNECTED)
        return self.lifecycle.state

    def close(self):
        self.lifecycle.transition(LifecycleState.STOPPING)
        self.runtime.cancel_active()
        if self.inbound_source is not None:
            self.inbound_source.close()
        self.runtime.close()
        self.lifecycle.transition(LifecycleState.STOPPED)


def build_application(config: AppConfig, *, inbound_source=None, sender=None, history=None, ai=None, logger=None, activity=None, scheduler=None):
    history_provider = history or InMemoryHistoryProvider()
    ai_service = ai or AIService(config.models)
    delivery = DeliveryQueue(config.database_path, max_attempts=config.max_attempts, retry_base_seconds=config.retry_base_seconds)
    scheduler_service = scheduler if scheduler is not None else Scheduler(config.database_path)
    runtime = BotRuntime(config, history=history_provider, ai=ai_service, sender=sender, delivery=delivery, conversations=ConversationStore(), logger=logger or EventLogger(), activity=activity, scheduler=scheduler_service)
    return RuntimeApplication(runtime, inbound_source)
