from __future__ import annotations

from core.contracts import DeliveryResult


class CallbackInboundSource:
    def __init__(self):
        self.handler = None

    def subscribe(self, handler):
        self.handler = handler

    def publish(self, message):
        if self.handler:
            return self.handler(message)
        return None

    def close(self):
        self.handler = None


class CallbackOutboundSender:
    def __init__(self, callback=None):
        self.callback, self.requests = callback, []

    def send(self, request):
        self.requests.append(request)
        return self.callback(request) if self.callback else DeliveryResult("sent", request.delivery_id, f"fake-{request.delivery_id}")
