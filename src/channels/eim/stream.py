from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from collections.abc import Mapping

from channels.inbound.eim import message_from_msgnotice
from channels.outbound.correlation import OutboundCorrelation
from channels.outbound.mapping import message_from_sendmsg
from core.contracts import RuntimeEvent, RuntimeEventSink


class EimMessageSource:
    """Projects one resident eIM session into normalized Runtime messages."""

    def __init__(
        self,
        session,
        *,
        bot_name="",
        protocol_user_id,
        employees: Mapping[str, str] | None = None,
        member_names: Mapping[str, Mapping[str, str]] | None = None,
        correlation: OutboundCorrelation | None = None,
        event_sink: RuntimeEventSink | None = None,
        workers=8,
    ):
        self.session = session
        self.bot_name = bot_name
        self.protocol_user_id = str(protocol_user_id or "").strip()
        if not self.protocol_user_id:
            raise ValueError("E 家消息源必须绑定协议用户 ID")
        self.correlation = correlation or OutboundCorrelation()
        self.employees = {str(key): str(value).strip() for key, value in (employees or {}).items() if str(value).strip()}
        self.member_names = {
            str(conversation): {
                str(member): str(name).strip()
                for member, name in members.items()
                if str(name).strip()
            }
            for conversation, members in (member_names or {}).items()
        }
        self.events = event_sink
        self.handler = None
        self._workers = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="ehome-message")
        self._subscribed = False
        self._closed = False

    def subscribe(self, handler):
        if self._closed:
            raise RuntimeError("E 家消息源已经关闭")
        self.handler = handler
        if not self._subscribed:
            self.session.subscribe(self._receive)
            self._subscribed = True

    def _receive(self, payload: dict[str, object]) -> None:
        event = payload.get("event")
        self._status(payload)
        try:
            if event == "message_notice":
                message = message_from_msgnotice(
                    payload,
                    bot_name=self.bot_name,
                    protocol_user_id=self.protocol_user_id,
                )
                self._submit(
                    self._with_sender_name(message),
                    dispatch=True,
                )
            elif event == "outbound_message":
                provisional = message_from_sendmsg(payload, origin="operator")
                delivery_id = self.correlation.consume(provisional.conversation, provisional.text)
                origin = "automation" if delivery_id else "operator"
                message = message_from_sendmsg(payload, origin=origin)
                self._submit(self._with_sender_name(message), dispatch=origin == "operator")
        except ValueError as exc:
            self._publish(RuntimeEvent("channel_message_rejected", state="rejected", detail=str(exc)))
            return

    def _submit(self, message, *, dispatch: bool) -> None:
        if not self._closed:
            self._workers.submit(self._dispatch, message, dispatch)

    def _dispatch(self, message, dispatch: bool) -> None:
        self._publish(
            RuntimeEvent(
                "channel_message_observed",
                conversation=message.conversation,
                message_id=message.message_id,
                state="observed",
                text=message.text,
                data={
                    "message_type": message.message_type,
                    "direction": message.direction,
                    "origin": message.origin,
                    "sender_id": message.actor.actor_id,
                    "sender_name": message.actor.display_name,
                    "mentioned_bot": message.mentioned_bot,
                    "dispatched": dispatch,
                },
            )
        )
        if dispatch and self.handler:
            self.handler(message)

    def _with_sender_name(self, message):
        """Complete the stable message contract from the startup directory snapshot."""
        sender_id = message.actor.actor_id.strip()
        if message.origin == "operator" and sender_id == self.protocol_user_id and self.bot_name:
            name = self.bot_name
        else:
            name = message.actor.display_name.strip()
            if not name and message.conversation.conversation_type == "group":
                name = self.member_names.get(message.conversation.conversation_id, {}).get(sender_id, "")
            if not name:
                name = self.employees.get(sender_id, "")
        return message if name == message.actor.display_name else replace(
            message,
            actor=replace(message.actor, display_name=name),
        )

    def _status(self, payload: dict[str, object]) -> None:
        self._publish(
            RuntimeEvent(
                "channel_status",
                state=str(payload.get("event") or "unknown"),
                detail=str(payload.get("detail") or payload.get("error") or payload.get("reason") or ""),
                data=dict(payload),
            )
        )

    def _publish(self, event: RuntimeEvent) -> None:
        if self.events is None:
            return
        try:
            self.events.publish(event)
        except Exception:
            return

    def online(self) -> bool:
        return self.session.online()

    def ready(self) -> bool:
        return self.session.ready()

    @property
    def stop_reason(self) -> str:
        return self.session.stop_reason

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._subscribed:
            self.session.unsubscribe(self._receive)
            self._subscribed = False
        self._workers.shutdown(wait=True)
        self.handler = None
