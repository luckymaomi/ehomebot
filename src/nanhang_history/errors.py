from __future__ import annotations


class HistoryError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class LoggedOutError(HistoryError):
    def __init__(self, message: str = "检测到退出登录，已停止"):
        super().__init__("logged_out", message)
