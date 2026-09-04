class BotError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code, self.retryable = code, retryable


class AIError(BotError):
    pass


class DeliveryError(BotError):
    pass


class UnsupportedAttachmentError(BotError):
    def __init__(self, message: str = "附件类型不受支持"):
        super().__init__("unsupported_attachment", message)
