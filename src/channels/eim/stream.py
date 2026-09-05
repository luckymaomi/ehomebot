from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from channels.inbound.eim import message_from_msgnotice
from channels.outbound.correlation import OutboundCorrelation
from channels.outbound.mapping import message_from_sendmsg


class EimMessageSource:
    """Projects one resident eIM session into normalized Runtime messages."""

    def __init__(
        self,
        session,
        *,
        bot_name="",
        current_account_id,
        correlation: OutboundCorrelation | None = None,
        status_handler=None,
        message_observer=None,
        workers=8,
    ):
        self.session = session
        self.bot_name = bot_name
        self.current_account_id = str(current_account_id or "").strip()
        if not self.current_account_id:
            raise ValueError("E 家消息源必须绑定当前账号 ID")
        self.correlation = correlation or OutboundCorrelation()
        self.status_handler = status_handler
        self.message_observer = message_observer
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
                self._submit(
                    message_from_msgnotice(
                        payload,
                        bot_name=self.bot_name,
                        current_account_id=self.current_account_id,
                    ),
                    dispatch=True,
                )
            elif event == "outbound_message":
                provisional = message_from_sendmsg(payload, origin="operator")
                delivery_id = self.correlation.consume(provisional.conversation, provisional.text)
                origin = "automation" if delivery_id else "operator"
                metadata = dict(payload)
                if delivery_id:
                    metadata["delivery_id"] = delivery_id
                message = message_from_sendmsg(metadata, origin=origin)
                self._submit(message, dispatch=origin == "operator")
        except ValueError:
            return

    def _submit(self, message, *, dispatch: bool) -> None:
        if not self._closed:
            self._workers.submit(self._dispatch, message, dispatch)

    def _dispatch(self, message, dispatch: bool) -> None:
        if self.message_observer:
            self.message_observer(message)
        if dispatch and self.handler:
            self.handler(message)

    def _status(self, payload: dict[str, object]) -> None:
        if self.status_handler:
            self.status_handler(payload)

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
