from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PromptConfig:
    system: str = "你是 EhomeBot，回答准确、简洁，并遵守当前会话规则。"
    summary: str = "请总结以下历史对话。只输出一个自然、活泼的纯文本段落，禁止使用 Markdown、标题、列表、编号或分段。"


class PromptBuilder:
    def __init__(self, config: PromptConfig | None = None):
        self.config = config or PromptConfig()

    def system(self, purpose: str = "reply") -> str:
        return self.config.summary if purpose == "summary" else self.config.system

    def summary(self, days: int | None, transcript: str) -> str:
        period = "全部可用历史" if days is None else f"最近 {days} 天"
        return f"{self.config.summary}\n时间范围：{period}\n\n{transcript}"

    def summary_request(self, days: int | None, *, sender_id: str = "", sender_name: str = "") -> str:
        filters = []
        if sender_id:
            filters.append(f"发送人 ID：{sender_id}")
        if sender_name:
            filters.append(f"发送人：{sender_name}")
        suffix = f"；{'；'.join(filters)}" if filters else ""
        period = "全部可用历史" if days is None else f"最近 {days} 天"
        return (
            f"{self.config.summary}\n"
            f"请先调用 history_query 查询当前会话的{period}{suffix}，"
            "再根据工具返回的完整事实生成总结。没有消息时直接说明。"
        )
