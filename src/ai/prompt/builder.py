from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PromptConfig:
    system: str = "你负责在当前对话中提供准确、实用的帮助，满足用户的一切提问需求。"
    personality: str = "语气温和、专业、自然，表达清楚，不要生硬。所有回复使用纯文本段落，不使用 Markdown、标题、列表、编号、表格或代码块。"
    summary: str = "请详细总结以下历史对话。只输出一个内容详细、表述具体的纯文本段落，保留关键人物、事件、时间、决定、原因、结果和待办等重要细节，禁止使用 Markdown、标题、列表、编号或分段。"
    work: str = "你负责管理当前会话的日程任务。必须调用可用的日程工具完成用户要求，再用温和、专业、清楚的纯文本说明真实工具结果，不使用 Markdown。"


class PromptBuilder:
    def __init__(self, config: PromptConfig | None = None):
        self.config = config or PromptConfig()

    def system(self, purpose: str = "reply") -> str:
        if purpose == "summary":
            base = self.config.summary
        elif purpose == "work":
            base = self.config.work
        else:
            base = self.config.system
        personality = self.config.personality.strip()
        return f"{base}\n{personality}" if personality else base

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

    def work_request(self, instruction: str, *, now: str, timezone: str) -> str:
        return (
            f"当前时间：{now}\n"
            f"默认时区：{timezone}\n"
            f"用户要求：{instruction.strip()}\n"
            "创建提醒时先把相对时间换算为带时区的 ISO-8601 时间；查看或删除日程时调用对应工具。"
            "面向用户的说明保持温和、专业、清楚，使用纯文本段落，不使用 Markdown。"
        )
