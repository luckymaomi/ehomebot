from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ai.agent.service import AIService
from ai.tools.registry import ToolRegistry
from core.contracts import CanonicalMessage, RuntimeEvent, RuntimeEventSink
from core.errors import AIError
from features.registry import EntertainmentRegistry
from policy.keywords import KeywordMatch


class RuntimeAIGenerator:
    def __init__(
        self,
        *,
        ai: AIService,
        entertainment: EntertainmentRegistry,
        tools: ToolRegistry,
        event_sink: RuntimeEventSink,
    ):
        self.ai = ai
        self.entertainment = entertainment
        self.tools = tools
        self.events = event_sink

    def generate(
        self,
        message: CanonicalMessage,
        match: KeywordMatch | None,
        *,
        cancel_event,
        turn_id: str = "",
    ) -> str:
        if match and self.entertainment.has_route(match.kind):
            reply = self.entertainment.fetch(match.kind)
            if cancel_event.is_set():
                raise AIError("cancelled", "当前回复已停止")
            return reply

        timezone_name = "Asia/Shanghai"
        now = datetime.now(ZoneInfo(timezone_name)).isoformat(timespec="seconds")
        directives = []
        if match and match.kind == "summary":
            evidence = self._prefetch_summary_evidence(
                message,
                match.argument,
                cancel_event=cancel_event,
                turn_id=turn_id,
            )
            directives.append(
                "这是明确的历史总结命令。以下是 Runtime 已取得的 history_query 工具证据："
                f"{evidence}。请直接依据该证据生成总结。"
            )
        result = self.ai.generate(
            message,
            runtime_facts=(
                f"Current time: {now}",
                f"Timezone: {timezone_name}",
                f"Conversation: {message.conversation.value}",
                f"Current actor: {message.actor.display_name or message.actor.actor_id}",
                *directives,
            ),
            tools=ToolRegistry() if match and match.kind == "summary" else self.tools,
            tool_defaults={
                "exclude_message_id": message.message_id,
                "cancel_event": cancel_event,
                "cwd": Path(__file__).resolve().parents[2],
            },
            cancel_event=cancel_event,
            event_sink=self.events,
            turn_id=turn_id,
            include_skill_index=not (match and match.kind == "summary"),
        )
        return result.text

    def _prefetch_summary_evidence(self, message, argument: str, *, cancel_event, turn_id) -> str:
        if cancel_event.is_set():
            raise AIError("cancelled", "当前回复已停止", retryable=False)
        values = {"all_history": True} if argument.strip() == "全部" else {"days": int(argument)}
        tool_name = "history_query"
        arguments = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
        self._publish_tool_event("tool_started", message, tool_name, turn_id, arguments=arguments)
        try:
            result = self.tools.execute(
                tool_name,
                arguments,
                conversation=message.conversation,
                defaults={
                    "exclude_message_id": message.message_id,
                    "cancel_event": cancel_event,
                    "cwd": Path(__file__).resolve().parents[2],
                },
            )
        except Exception as exc:
            self._publish_tool_event("tool_failed", message, tool_name, turn_id, detail=str(exc))
            raise AIError("history_query_failed", f"历史查询未完成：{exc}", retryable=True) from exc
        if cancel_event.is_set():
            raise AIError("cancelled", "当前回复已停止", retryable=False)
        self._publish_tool_event("tool_finished", message, tool_name, turn_id, detail=result.content)
        return result.content

    def _publish_tool_event(self, kind, message, tool_name, turn_id, *, arguments="", detail=""):
        try:
            self.events.publish(RuntimeEvent(
                kind,
                conversation=message.conversation,
                message_id=message.message_id,
                turn_id=turn_id,
                tool_name=tool_name,
                state="completed" if kind == "tool_finished" else ("failed" if kind == "tool_failed" else "running"),
                ok=False if kind == "tool_failed" else (True if kind == "tool_finished" else None),
                detail=detail,
                data={"arguments": arguments, "output": detail} if arguments or detail else {},
            ))
        except Exception:
            return
