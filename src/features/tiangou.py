from __future__ import annotations

import urllib.error
import urllib.request

from features.content import ContentProviderError


class LoveDiaryProvider:
    """Fetch one random entry from the Tiangou diary service."""

    endpoint = "https://api.pearapi.ai/api/jdyl/qinghua.php"

    def __init__(self, *, timeout: float = 10.0):
        self.timeout = timeout

    def fetch(self) -> str:
        request = urllib.request.Request(self.endpoint, method="GET", headers={"Accept": "text/plain"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                value = response.read().decode("utf-8").strip()
        except (urllib.error.URLError, TimeoutError, UnicodeDecodeError) as exc:
            raise ContentProviderError("舔狗日记服务暂时不可用，请稍后再试。") from exc
        if not value:
            raise ContentProviderError("舔狗日记服务返回为空，请稍后再试。")
        return value
