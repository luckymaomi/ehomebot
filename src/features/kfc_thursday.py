from __future__ import annotations

import json
import urllib.error
import urllib.request

from features.content import ContentProviderError


class KfcThursdayProvider:
    """Fetch one random Crazy Thursday copy."""

    endpoint = "https://api.pearapi.ai/api/kfc"
    success_codes = frozenset({0, 1, 200})

    def __init__(self, *, timeout: float = 10.0):
        self.timeout = timeout

    def fetch(self) -> str:
        request = urllib.request.Request(
            f"{self.endpoint}?type=json",
            method="GET",
            headers={"Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ContentProviderError("疯狂星期四服务暂时不可用，发送“菜单”查看所有功能。") from exc
        if not isinstance(payload, dict) or self._code(payload.get("code")) not in self.success_codes:
            raise ContentProviderError("疯狂星期四服务返回异常，请稍后再试。")
        value = payload.get("text")
        if not isinstance(value, str) or not value.strip():
            raise ContentProviderError("疯狂星期四服务暂无文案，请稍后再试。")
        return value.strip()

    @staticmethod
    def _code(value: object) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
