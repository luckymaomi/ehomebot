from __future__ import annotations


class HistoryError(RuntimeError):
    def __init__(self, code: str, message: str, *, retryable: bool | None = None,
                 stage: str = "run", details: dict[str, object] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = code in {"network_error", "capture_unavailable", "auth_timeout"} if retryable is None else retryable
        self.stage = stage
        self.details = details or {}

    def as_dict(self) -> dict[str, object]:
        return {"schema_version": "1.0", "error": {"code": self.code, "message": self.message,
                "retryable": self.retryable, "stage": self.stage, "details": self.details}}


class LoggedOutError(HistoryError):
    def __init__(self, message: str = "检测到退出登录，已停止"):
        super().__init__("logged_out", message, stage="auth")
