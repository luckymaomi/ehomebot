from __future__ import annotations

import urllib.error
import urllib.request
from typing import Protocol


class PhraseProvider(Protocol):
    def fetch(self) -> str: ...


class PhraseProviderError(RuntimeError):
    pass


class LoveDiaryProvider:
    """Fetches one random love-letter diary entry from the phrase service."""

    endpoint = "https://api.pearapi.ai/api/jdyl/qinghua.php"

    def __init__(self, *, timeout: float = 10.0):
        self.timeout = timeout

    def fetch(self) -> str:
        request = urllib.request.Request(self.endpoint, method="GET", headers={"Accept": "text/plain"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                value = response.read().decode("utf-8").strip()
        except (urllib.error.URLError, TimeoutError, UnicodeDecodeError) as exc:
            raise PhraseProviderError("舔狗日记服务请求失败") from exc
        if not value:
            raise PhraseProviderError("舔狗日记服务返回为空")
        return value


class FakePhraseProvider:
    def __init__(self, value: str = "今天也要认真喜欢你"):
        self.value, self.calls = value, 0

    def fetch(self) -> str:
        self.calls += 1
        return self.value
