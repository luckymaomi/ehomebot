from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

from ai.tools.registry import ToolDefinition, ToolInvocationContext, ToolResult


USER_AGENT = "EhomeBot/1.0"


def definitions() -> tuple[ToolDefinition, ...]:
    return (
        ToolDefinition(
            "web_search",
            "搜索网页并返回候选标题、URL 和摘要。",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1},
                    "count": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            _search,
            read_only=True,
            timeout_seconds=20.0,
        ),
        ToolDefinition(
            "web_read",
            "读取 HTTP 或 HTTPS 页面，提取可见文本；允许公网、私网、环回和本机地址。",
            {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "minLength": 1},
                    "max_chars": {"type": "integer", "minimum": 1000, "maximum": 100000, "default": 20000},
                },
                "required": ["url"],
                "additionalProperties": False,
            },
            _read,
            read_only=True,
            timeout_seconds=30.0,
        ),
    )


def _search(arguments: dict, context: ToolInvocationContext) -> ToolResult:
    query = str(arguments["query"]).strip()
    count = int(arguments.get("count", 5))
    url = "https://www.bing.com/search?" + urllib.parse.urlencode({"format": "rss", "q": query})
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=context.timeout_seconds) as response:
        payload = response.read(2_000_000)
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise RuntimeError("搜索服务返回了无效 XML") from exc
    items = []
    for item in root.findall("./channel/item")[:count]:
        items.append({
            "title": (item.findtext("title") or "").strip(),
            "url": (item.findtext("link") or "").strip(),
            "snippet": _normalize(item.findtext("description") or ""),
        })
    return ToolResult(json.dumps({"query": query, "count": len(items), "items": items}, ensure_ascii=False, separators=(",", ":")))


def _read(arguments: dict, context: ToolInvocationContext) -> ToolResult:
    url = str(arguments["url"]).strip()
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("url 必须是完整的 HTTP 或 HTTPS 地址")
    max_chars = int(arguments.get("max_chars", 20000))
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=context.timeout_seconds) as response:
        raw = response.read(5_000_000)
        content_type = response.headers.get_content_type()
        charset = response.headers.get_content_charset() or "utf-8"
        final_url = response.geturl()
    text = raw.decode(charset, errors="replace")
    title = ""
    if content_type in {"text/html", "application/xhtml+xml"}:
        parser = _VisibleTextParser()
        parser.feed(text)
        title = _normalize(parser.title)
        text = _normalize(" ".join(parser.parts))
    truncated = len(text) > max_chars
    payload = {
        "url": final_url,
        "content_type": content_type,
        "title": title,
        "truncated": truncated,
        "content": text[:max_chars],
    }
    return ToolResult(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


class _VisibleTextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._ignored_depth = 0
        self._in_title = False

    def handle_starttag(self, tag, _attrs):
        if tag in {"script", "style", "noscript", "svg"}:
            self._ignored_depth += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "svg"} and self._ignored_depth:
            self._ignored_depth -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._ignored_depth:
            return
        if self._in_title:
            self.title += data
        self.parts.append(data)
