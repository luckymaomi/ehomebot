from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any

from features.content import ContentProviderError


class DailyHotProvider:
    """Fetch the platform list or a named platform's current hot list."""

    endpoint = "https://api.pearapi.ai/api/dailyhot/"

    def __init__(self, *, timeout: float = 10.0):
        self.timeout = timeout

    def fetch(self, platform: str = "") -> str:
        platform = str(platform or "").strip()
        url = self.endpoint
        if platform:
            url = f"{url}?{urllib.parse.urlencode({'title': platform})}"
        request = urllib.request.Request(
            url,
            method="GET",
            headers={"Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ContentProviderError("热榜服务暂时不可用，发送“菜单”查看所有功能。") from exc
        if not isinstance(payload, dict):
            raise ContentProviderError("热榜服务返回异常，请稍后再试。")
        if self._code(payload.get("code")) != 200:
            if platform:
                raise ContentProviderError("不支持的热榜平台，请先发送“热榜”查看可用平台。")
            raise ContentProviderError("热榜服务返回异常，请稍后再试。")
        if not platform:
            return self._format_platforms(payload)
        return self._format_board(payload, platform)

    def fetch_for(self, platform: str) -> str:
        return self.fetch(platform)

    @staticmethod
    def _code(value: object) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _format_platforms(payload: Mapping[str, Any]) -> str:
        data = payload.get("data")
        platforms = data.get("platforms") if isinstance(data, Mapping) else None
        if not isinstance(platforms, list):
            raise ContentProviderError("热榜服务返回异常，请稍后再试。")
        names = [str(item).strip() for item in platforms if str(item).strip()]
        if not names:
            raise ContentProviderError("热榜服务暂无平台，请稍后再试。")
        return "可用热榜平台：" + "、".join(names) + "\n发送“热榜 平台名”查看对应榜单。"

    @classmethod
    def _format_board(cls, payload: Mapping[str, Any], platform: str) -> str:
        data = payload.get("data")
        if not isinstance(data, list):
            raise ContentProviderError("热榜服务暂无内容，请稍后再试。")
        title = str(payload.get("title") or platform).strip() or platform
        board_type = str(payload.get("type") or "热榜").strip() or "热榜"
        total = payload.get("total")
        header = f"{title}{board_type}"
        if isinstance(total, int) and total >= 0:
            header += f"（共{total}条）"
        lines = [header]
        for index, item in enumerate(data, start=1):
            if not isinstance(item, Mapping):
                continue
            item_title = str(item.get("title") or "").strip()
            if not item_title:
                continue
            detail = []
            author = str(item.get("author") or "").strip()
            hot = item.get("hot")
            if author:
                detail.append(author)
            if hot not in (None, ""):
                detail.append(f"热度{hot}")
            suffix = f"（{'，'.join(detail)}）" if detail else ""
            lines.append(f"{index}. {item_title}{suffix}")
        if len(lines) == 1:
            raise ContentProviderError("热榜服务暂无内容，请稍后再试。")
        return "\n".join(lines)
