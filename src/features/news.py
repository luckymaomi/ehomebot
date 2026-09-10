from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from features.content import ContentProviderError


class DailyNewsProvider:
    """Fetch the current 60-second news list."""

    endpoint = "https://api.pearapi.ai/api/60s/"

    def __init__(self, *, timeout: float = 10.0):
        self.timeout = timeout

    def fetch(self) -> str:
        request = urllib.request.Request(
            self.endpoint,
            method="GET",
            headers={"Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ContentProviderError("今日新闻服务暂时不可用，发送“菜单”查看所有功能。") from exc
        if not isinstance(payload, dict) or self._code(payload.get("code")) != 200:
            raise ContentProviderError("今日新闻服务返回异常，请稍后再试。")
        value = self._lines(payload.get("data"))
        if not value:
            raise ContentProviderError("今日新闻服务暂无内容，请稍后再试。")
        return value

    @staticmethod
    def _code(value: object) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _lines(data: Any) -> str:
        if isinstance(data, list):
            return "\n".join(str(item).strip() for item in data if str(item).strip())
        if isinstance(data, str):
            return data.strip()
        return ""
