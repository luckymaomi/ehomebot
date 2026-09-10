from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any

from features.content import ContentProviderError


class FortuneProvider:
    """Fetch today's fortune for one of the supported zodiac names."""

    endpoint = "https://api.pearapi.ai/api/xzys/"
    zodiac_names = (
        "白羊",
        "金牛",
        "双子",
        "巨蟹",
        "狮子",
        "处女",
        "天秤",
        "天蝎",
        "射手",
        "摩羯",
        "水瓶",
        "双鱼",
    )

    def __init__(self, *, timeout: float = 10.0):
        self.timeout = timeout

    def fetch(self) -> str:
        return "可查询星座：" + "、".join(self.zodiac_names) + "\n发送“运势 星座”查看今日运势。"

    def fetch_for(self, zodiac: str) -> str:
        zodiac = str(zodiac or "").strip()
        if zodiac not in self.zodiac_names:
            raise ContentProviderError("不支持的星座，请先发送“运势”查看可用星座。")
        url = f"{self.endpoint}?{urllib.parse.urlencode({'xz': zodiac})}"
        request = urllib.request.Request(
            url,
            method="GET",
            headers={"Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ContentProviderError("运势服务暂时不可用，发送“菜单”查看所有功能。") from exc
        if not isinstance(payload, Mapping):
            raise ContentProviderError("运势服务返回异常，请稍后再试。")
        if self._code(payload.get("code")) != 200:
            message = str(payload.get("msg") or "运势服务返回异常，请稍后再试。").strip()
            raise ContentProviderError(message)
        data = payload.get("data")
        if not isinstance(data, Mapping):
            raise ContentProviderError("运势服务暂无内容，请稍后再试。")
        return self._format(data, zodiac)

    @staticmethod
    def _code(value: object) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _format(data: Mapping[str, Any], zodiac: str) -> str:
        title = str(data.get("title") or f"{zodiac}座今日运势").strip()
        lines = [title]
        fields = (
            ("综合", "alltext"),
            ("爱情", "lovetext"),
            ("事业", "worktext"),
            ("财运", "moneytext"),
            ("健康", "healthtxt"),
            ("幸运色", "luckycolor"),
            ("幸运数字", "luckynumber"),
            ("速配星座", "luckyconstellation"),
        )
        for label, key in fields:
            value = str(data.get(key) or "").strip()
            if value:
                lines.append(f"{label}：{value}")
        if len(lines) == 1:
            raise ContentProviderError("运势服务暂无内容，请稍后再试。")
        return "\n".join(lines)
