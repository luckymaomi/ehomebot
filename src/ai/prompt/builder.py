from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PromptConfig:
    system: str = "你是 EhomeBot，回答准确、简洁，并遵守当前会话规则。"
    summary: str = "请总结以下会话消息，输出主题、关键结论、待办事项和未解决问题。"


class PromptBuilder:
    def __init__(self, config: PromptConfig | None = None):
        self.config = config or PromptConfig()

    def system(self, purpose: str = "reply") -> str:
        return self.config.summary if purpose == "summary" else self.config.system

    def summary(self, days: int, transcript: str) -> str:
        return f"{self.config.summary}\n时间范围：最近 {days} 天\n\n{transcript}"

    def summary_request(self, days: int, *, sender_id: str = "", sender_name: str = "") -> str:
        filters = []
        if sender_id:
            filters.append(f"发送人 ID：{sender_id}")
        if sender_name:
            filters.append(f"发送人：{sender_name}")
        suffix = f"；{'；'.join(filters)}" if filters else ""
        return (
            f"{self.config.summary}\n"
            f"请先调用 history_query 查询当前会话最近 {days} 天的消息{suffix}，"
            "再根据工具返回的完整事实生成总结。没有消息时直接说明。"
        )
