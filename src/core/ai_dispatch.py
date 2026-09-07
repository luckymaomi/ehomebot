from __future__ import annotations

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
        history_tools=None,
        event_sink: RuntimeEventSink,
    ):
        self.ai = ai
        self.entertainment = entertainment
        self.tools = tools
        self.history_tools = history_tools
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
            if self.history_tools is None:
                raise AIError("history_query_failed", "历史查询未配置", retryable=False)
            self._publish_tool_event("tool_started", message, "history_query", turn_id, arguments=match.argument)
            try:
                records = self.history_tools.iter_records(
                    message.conversation,
                    {"all_history": True} if match.argument.strip() == "全部" else {"days": int(match.argument)},
                    exclude_message_id=message.message_id,
                    cancel_event=cancel_event,
                )
                result = self.ai.summarize_history(
                    message,
                    records,
                    argument=match.argument,
                    cancel_event=cancel_event,
                    event_sink=self.events,
                    turn_id=turn_id,
                )
            except AIError:
                self._publish_tool_event("tool_failed", message, "history_query", turn_id, detail="历史总结失败")
                raise
            except Exception as exc:
                self._publish_tool_event("tool_failed", message, "history_query", turn_id, detail=str(exc))
                raise AIError("history_query_failed", f"历史查询未完成：{exc}", retryable=True) from exc
            self._publish_tool_event("tool_finished", message, "history_query", turn_id, detail="已读取全部可用分页并完成分块总结")
            return result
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
