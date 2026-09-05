from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from core.contracts import AIRequest, ConversationKey
from core.errors import AIError
from ai.prompt.builder import PromptBuilder


class MessageSummaryService:
    def __init__(self, history, ai, *, default_days=3, max_messages=200, prompts=None):
        self.history, self.ai, self.default_days, self.max_messages = history, ai, default_days, max_messages
        self.prompts = prompts or PromptBuilder()

    def parse_days(self, text) -> int | None:
        if any(marker in (text or "").strip().lower() for marker in ("全部", "所有", "all")):
            return None
        match = re.search(r"(\d+)\s*(?:天|日|days?)?", text or "")
        days = int(match.group(1)) if match else self.default_days
        if not 1 <= days <= 180:
            raise ValueError("总结时间范围为 1 到 180 天")
        return days

    def summarize(self, conversation: ConversationKey, argument="", *, messages=None):
        days = self.parse_days(argument)
        end = datetime.now(timezone.utc)
        start = datetime.min.replace(tzinfo=timezone.utc) if days is None else end - timedelta(days=days)
        source = messages if messages is not None else self.history.load_range(conversation, start, end)
        values = []
        for item in source:
            sent_at = item.sent_at if item.sent_at.tzinfo else item.sent_at.replace(tzinfo=timezone.utc)
            if start <= sent_at < end:
                values.append(item)
        values = tuple(values)[-self.max_messages:]
        if not values:
            return "全部可用历史中没有可总结的消息。" if days is None else f"最近 {days} 天没有可总结的消息。"
        transcript = "\n".join(f"{item.sent_at.isoformat()} {item.sender_name or item.sender_id}: {item.text or '[' + item.message_type + ']'}" for item in values)
        request = AIRequest(conversation, None, self.prompts.summary(days, transcript), history=values, purpose="summary")
        response = self.ai.generate(request)
        if not response.text.strip():
            raise AIError("empty_summary", "AI 总结为空")
        return response.text.strip()

    def build_tool_request(self, conversation: ConversationKey, argument="", *, sender_id="", sender_name=""):
        days = self.parse_days(argument)
        prompt = self.prompts.summary_request(days, sender_id=sender_id, sender_name=sender_name)
        return AIRequest(conversation, None, prompt, purpose="summary")
