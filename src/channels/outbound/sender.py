from __future__ import annotations

from channels.eim.errors import EimSessionError
from channels.outbound.correlation import OutboundCorrelation
from core.contracts import DeliveryResult


class EimOutboundSender:
    """Delivers queued text through the application's resident eIM session."""

    def __init__(self, session, *, correlation: OutboundCorrelation | None = None):
        self.session = session
        self.correlation = correlation or OutboundCorrelation()

    def send(self, request):
        self.correlation.register(request)
        try:
            receipt = self.session.send(request.conversation, request.text)
        except EimSessionError as exc:
            self.correlation.discard(request)
            return DeliveryResult(
                "failed",
                request.delivery_id,
                error=str(exc),
                retryable=bool(exc.retryable),
            )
        except Exception as exc:
            self.correlation.discard(request)
            return DeliveryResult(
                "failed",
                request.delivery_id,
                error=f"E 家常驻发送失败：{exc}",
                retryable=True,
            )
        if (
            receipt.builder_count != 1
            or receipt.ack_count != 1
            or receipt.ack_result != 0
        ):
            self.correlation.discard(request)
            return DeliveryResult(
                "failed",
                request.delivery_id,
                error="消息未取得唯一 buildSendMsgReq 和 SendMsgAck result:0",
                retryable=False,
            )
        return DeliveryResult(
            "sent",
            request.delivery_id,
            remote_message_id=receipt.message_id,
        )
