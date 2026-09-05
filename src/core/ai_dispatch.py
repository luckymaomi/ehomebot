from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

from ai.agent.service import AIService
from ai.context.manager import ContextManager
from ai.prompt.builder import PromptBuilder
from ai.skills.catalog import SkillCatalog
from ai.tools.registry import ToolRegistry
from core.contracts import AIRequest, MessageEvent, RuntimeEventSink
from core.errors import AIError
from features.registry import EntertainmentRegistry
from history.summary import MessageSummaryService
from policy.keywords import KeywordMatch


class RuntimeAIGenerator:
    """Owns route-specific AI requests while Runtime owns turn orchestration."""

    def __init__(
        self,
        *,
        ai: AIService,
        summary: MessageSummaryService,
        prompts: PromptBuilder,
        entertainment: EntertainmentRegistry,
        skills: SkillCatalog,
        context: ContextManager,
        history_tools: ToolRegistry,
        schedule_tools: ToolRegistry,
        event_sink: RuntimeEventSink,
    ):
        self.ai = ai
        self.summary = summary
        self.prompts = prompts
        self.entertainment = entertainment
        self.skills = skills
        self.context = context
        self.history_tools = history_tools
        self.schedule_tools = schedule_tools
        self.events = event_sink

    def generate(
        self,
        message: MessageEvent,
        match: KeywordMatch | None,
        *,
        cancel_event,
        owner_name: str,
        turn_id: str = "",
    ) -> str:
        if match and match.kind == "summary":
            return self._generate_summary(message, match.argument, cancel_event, turn_id)
        if match and match.kind == "work":
            return self._generate_schedule(message, match.argument, cancel_event, owner_name, turn_id)
        if match and self.entertainment.has_route(match.kind):
            reply = self.entertainment.fetch(match.kind)
            if cancel_event.is_set():
                raise AIError("cancelled", "当前回复已停止")
            return reply
        snapshot = self.context.build(message.conversation, exclude_message_id=message.message_id)
        request = AIRequest(
            message.conversation,
            message,
            message.text,
            history=snapshot.messages,
            attachments=message.attachments,
            model=self.ai.active_model,
            skill_index=self.skills.index(),
        )
        response = self.ai.generate(
            request,
            tools=self.history_tools,
            cancel_event=cancel_event,
            event_sink=self.events,
            turn_id=turn_id,
        )
        return response.text

    def _generate_summary(self, message: MessageEvent, argument: str, cancel_event, turn_id: str) -> str:
        days, sender_id, sender_name = self._summary_options(argument)
        request = self.summary.build_tool_request(
            message.conversation,
            "全部" if days is None else f"{days}天",
            sender_id=sender_id,
            sender_name=sender_name,
        )
        request = replace(request, skill_index=self.skills.index())
        response = self.ai.generate(
            request,
            tools=self.history_tools,
            tool_defaults={
                "days": days,
                "all_history": days is None,
                "sender_id": sender_id,
                "sender_name": sender_name,
                "exclude_message_id": message.message_id,
            },
            cancel_event=cancel_event,
            event_sink=self.events,
            turn_id=turn_id,
        )
        if not any(trace.ok and trace.name == "history_query" for trace in response.tool_trace):
            raise AIError("history_tool_required", "模型没有成功执行历史查询工具", retryable=False)
        return response.text

    def _generate_schedule(
        self,
        message: MessageEvent,
        argument: str,
        cancel_event,
        owner_name: str,
        turn_id: str,
    ) -> str:
        timezone_name = "Asia/Shanghai"
        now = datetime.now(ZoneInfo(timezone_name)).isoformat(timespec="seconds")
        request = AIRequest(
            message.conversation,
            message,
            self.prompts.work_request(argument, now=now, timezone=timezone_name),
            model=self.ai.active_model,
            purpose="work",
            skill_index=self.skills.index(),
        )
        response = self.ai.generate(
            request,
            tools=self.schedule_tools,
            tool_defaults={"owner_name": owner_name},
            cancel_event=cancel_event,
            event_sink=self.events,
            turn_id=turn_id,
        )
        successful_tools = [trace for trace in response.tool_trace if trace.ok and trace.name.startswith("schedule_")]
        if not successful_tools:
            raise AIError("schedule_tool_required", "模型没有成功执行日程工具", retryable=False)
        return response.text or "日程操作已完成。"

    def _summary_options(self, argument: str):
        tokens = (argument or "").split()
        days = self.summary.parse_days(argument)
        sender_id = ""
        sender_name = ""
        for token in tokens:
            if token.startswith("sender="):
                sender_id = token.split("=", 1)[1]
            elif token.startswith("@"):
                sender_name = token[1:]
        return days, sender_id, sender_name
