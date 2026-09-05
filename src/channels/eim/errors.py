class EimUnavailableError(RuntimeError):
    pass


class EimSessionError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


class EimSendError(EimSessionError):
    pass
