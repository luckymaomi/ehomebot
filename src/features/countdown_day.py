from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from features.content import ContentProviderError


class CountdownDayProvider:
    """Fetch the current countdown-day list as readable plain text."""

    endpoint = "https://api.pearapi.ai/api/countdownday/"

    def __init__(self, *, timeout: float = 10.0):
        self.timeout = timeout

    def fetch(self) -> str:
        request = urllib.request.Request(self.endpoint, method="GET", headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ContentProviderError("倒数日服务暂时不可用，发送“菜单”查看所有功能。") from exc
        if not isinstance(payload, dict) or payload.get("code") != 200:
            raise ContentProviderError("倒数日服务返回异常，请稍后再试。")
        value = self._text(payload.get("data"))
        if not value:
            raise ContentProviderError("倒数日服务暂无内容，请稍后再试。")
        return value

    @staticmethod
    def _text(data: Any) -> str:
        if isinstance(data, list):
            return "\n".join(str(item).strip() for item in data if isinstance(item, str) and item.strip())
        if isinstance(data, str):
            value = data.strip()
            if not value:
                return ""
            try:
                decoded = json.loads(value)
            except json.JSONDecodeError:
                return value
            if isinstance(decoded, list):
                return "\n".join(str(item).strip() for item in decoded if isinstance(item, str) and item.strip())
            return value
        return ""
