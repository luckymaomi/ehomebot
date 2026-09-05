from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Mapping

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
    channel_session: object | None = None
    lifecycle: Lifecycle = field(default_factory=Lifecycle)
    _closed: bool = False
    _activated: bool = False
    _auto_activate: bool = True

    def start(self, *, activate: bool = True):
        if self.inbound_source is None:
            self.lifecycle.transition(LifecycleState.WAITING_FOR_EIM)
            return
        if self._closed:
            raise RuntimeError("机器人应用已经关闭")
        self._auto_activate = activate
        self.lifecycle.transition(LifecycleState.STARTING)
        if self.channel_session is not None:
            self.channel_session.start()
        if activate:
            self._activate_when_possible()
        else:
            self.lifecycle.transition(LifecycleState.WAITING_FOR_EIM)

    def activate(self) -> bool:
        """Subscribe Runtime only after all external startup checks pass."""
        if self.inbound_source is None:
            self.lifecycle.transition(LifecycleState.WAITING_FOR_EIM)
            return False
        if self._activated:
            return self.lifecycle.state == LifecycleState.ONLINE
        return self._activate_when_possible()

    def _activate_when_possible(self) -> bool:
        channel = self.channel_session or self.inbound_source
        ready = getattr(channel, "ready", lambda: getattr(channel, "online", lambda: True)())()
        if not ready:
            self.lifecycle.transition(LifecycleState.WAITING_FOR_EIM)
            return False
        self.runtime.start(self.inbound_source)
        self._activated = True
        self.lifecycle.transition(LifecycleState.ONLINE)
        return True

    def refresh(self):
        """Synchronize the displayed lifecycle with the channel adapter."""
        if self.inbound_source is None:
            return self.lifecycle.state
        channel = self.channel_session or self.inbound_source
        online = getattr(channel, "online", lambda: True)()
        ready = getattr(channel, "ready", lambda: online)()
        if ready:
            if not self._activated and self._auto_activate:
                self._activate_when_possible()
            elif self._activated:
                self.lifecycle.transition(LifecycleState.ONLINE)
            else:
                self.lifecycle.transition(LifecycleState.WAITING_FOR_EIM)
        elif not online:
            reason = str(getattr(channel, "stop_reason", "") or "南航 E 家消息会话已断开")
            self.lifecycle.transition(LifecycleState.DISCONNECTED, reason=reason)
        return self.lifecycle.state

    def disconnect(self, reason: str) -> None:
        self.lifecycle.transition(LifecycleState.DISCONNECTED, reason=reason)

    def close(self, reason: str = ""):
        if self._closed:
            if reason:
                self.lifecycle.transition(LifecycleState.STOPPED, reason=reason)
            return
        self._closed = True
        self.lifecycle.transition(LifecycleState.STOPPING, reason=reason)
        self.runtime.cancel_active()
        if self.inbound_source is not None:
            self.inbound_source.close()
        if self.channel_session is not None:
            self.channel_session.close()
        self.runtime.close()
        self._activated = False
        self.lifecycle.transition(LifecycleState.STOPPED)


def build_application(config: AppConfig, *, inbound_source=None, channel_session=None, sender=None, history=None, ai=None, logger=None, activity=None, scheduler=None, conversation_names: Mapping[str, str] | None = None, mirror_conversation=None, bot_name: str = ""):
    history_provider = history or InMemoryHistoryProvider()
    ai_service = ai or AIService(config.models)
    delivery = DeliveryQueue(config.database_path, max_attempts=config.max_attempts, retry_base_seconds=config.retry_base_seconds)
    scheduler_service = scheduler if scheduler is not None else Scheduler(config.database_path)
    runtime = BotRuntime(config, history=history_provider, ai=ai_service, sender=sender, delivery=delivery, conversations=ConversationStore(), logger=logger or EventLogger(), activity=activity, scheduler=scheduler_service, conversation_names=conversation_names, mirror_conversation=mirror_conversation, bot_name=bot_name)
    return RuntimeApplication(runtime, inbound_source, channel_session)
