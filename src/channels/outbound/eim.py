from __future__ import annotations

from core.contracts import DeliveryResult


class EimOutboundSender:
    """Sends through the authorized command=61 native protocol adapter."""

    def __init__(self, send_command, authorized_conversations=None):
        self.send_command, self.authorized_conversations = send_command, authorized_conversations

    def send(self, request):
        if self.authorized_conversations is not None and request.conversation.value not in self.authorized_conversations:
            return DeliveryResult("failed", request.delivery_id, error="conversation_not_authorized")
        result = self.send_command(request)
        return result if isinstance(result, DeliveryResult) else DeliveryResult("sent", request.delivery_id, str(result or ""))
