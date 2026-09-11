from __future__ import annotations

import urllib.error
import urllib.request

from features.content import ContentProviderError


class HistoryTodayProvider:
    """Fetch today's historical events as the service's plain-text lines."""

    endpoint = "https://api.pearapi.ai/api/lsjt/"

    def __init__(self, *, timeout: float = 60.0):
        self.timeout = timeout

    def fetch(self) -> str:
        request = urllib.request.Request(
            self.endpoint,
            method="GET",
            headers={"Accept": "text/plain"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                value = response.read().decode("utf-8").strip()
        except (urllib.error.URLError, TimeoutError, UnicodeDecodeError) as exc:
            raise ContentProviderError("历史上的今天服务暂时不可用，发送“菜单”查看所有功能。") from exc
        if not value:
            raise ContentProviderError("历史上的今天服务暂无内容，请稍后再试。")
        return value
