class BotError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code, self.retryable = code, retryable


class AIError(BotError):
    pass


def user_facing_ai_error(error: AIError) -> str:
    if error.code in {"provider_request_too_large", "history_context_too_large", "history_record_too_large"}:
        return "当前上下文过长，AI服务暂时不可用"
    return "AI服务暂时不可用"


class DeliveryError(BotError):
    pass


class UnsupportedAttachmentError(BotError):
    def __init__(self, message: str = "附件类型不受支持"):
        super().__init__("unsupported_attachment", message)
