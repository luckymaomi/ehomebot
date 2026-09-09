from __future__ import annotations

import json
import urllib.error
import urllib.request

from features.content import ContentProviderError


class LoveDiaryProvider:
    """Fetch one random entry from the configured love-diary service."""

    endpoint = "https://v2.xxapi.cn/api/dog"

    def __init__(self, *, timeout: float = 10.0):
        self.timeout = timeout

    def fetch(self) -> str:
        request = urllib.request.Request(
            self.endpoint,
            method="GET",
            headers={"Accept": "application/json, text/plain"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ContentProviderError("舔狗日记服务暂时不可用，发送“菜单”查看所有功能。") from exc
        if not isinstance(payload, dict):
            raise ContentProviderError("舔狗日记服务返回异常，请稍后再试。")
        try:
            code = int(payload.get("code"))
        except (TypeError, ValueError):
            code = None
        if code != 200:
            raise ContentProviderError("舔狗日记服务返回异常，请稍后再试。")
        value = payload.get("data")
        if not isinstance(value, str) or not value.strip():
            raise ContentProviderError("舔狗日记服务暂无内容，请稍后再试。")
        return value.strip()
