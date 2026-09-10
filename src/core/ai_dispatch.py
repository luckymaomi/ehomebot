from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ai.agent.service import AIService
from ai.tools.registry import ToolRegistry
from core.contracts import CanonicalMessage, RuntimeEvent, RuntimeEventSink
from core.errors import AIError
from features.registry import EntertainmentRegistry
from policy.keywords import KeywordMatch


@dataclass(frozen=True, slots=True)
class GeneratedReply:
    text: str
    position: int = 1
    total: int = 1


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

    def generate_replies(
        self,
        message: CanonicalMessage,
        match: KeywordMatch | None,
        *,
        cancel_event,
        turn_id: str = "",
    ) -> Iterator[GeneratedReply]:
        if match and self.entertainment.has_route(match.kind):
            reply = self.entertainment.fetch(match.kind, match.argument if match.argument != match.kind else "")
            if cancel_event.is_set():
                raise AIError("cancelled", "当前回复已停止")
            yield GeneratedReply(reply)
            return

        timezone_name = "Asia/Shanghai"
        now = datetime.now(ZoneInfo(timezone_name)).isoformat(timespec="seconds")
        directives = []
        if match and match.kind == "summary":
            if self.history_tools is None:
                raise AIError("history_query_failed", "历史查询未配置", retryable=False)
            self._publish_tool_event("tool_started", message, "history_query", turn_id, arguments=match.argument)
            try:
                collection = self.history_tools.collect_records(
                    message.conversation,
                    {"all_history": True} if match.argument.strip() == "全部" else {"days": int(match.argument)},
                    exclude_message_id=message.message_id,
                    cancel_event=cancel_event,
                    on_page=lambda progress: self._publish_history_page(message, turn_id, progress),
                )
            except AIError:
                self._publish_tool_event("tool_failed", message, "history_query", turn_id, detail="历史总结失败")
                raise
            except Exception as exc:
                self._publish_tool_event("tool_failed", message, "history_query", turn_id, detail=str(exc))
                raise AIError("history_query_failed", f"历史查询未完成：{exc}", retryable=True) from exc
            self._publish_tool_event(
                "tool_finished",
                message,
                "history_query",
                turn_id,
                detail="已读取全部可用分页",
                data={"history": self._history_stats(collection)},
            )
            offset = 0
            for section in self.ai.summarize_history(
                message,
                collection.records,
                argument=match.argument,
                cancel_event=cancel_event,
                event_sink=self.events,
                turn_id=turn_id,
            ):
                section_records = collection.records[offset:offset + section.record_count]
                offset += section.record_count
                yield GeneratedReply(
                    self._format_history_section(collection, section_records, section.position, section.total, section.text),
                    section.position,
                    section.total,
                )
            return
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
        yield GeneratedReply(result.text)

    def _publish_tool_event(self, kind, message, tool_name, turn_id, *, arguments="", detail="", data: Mapping[str, object] | None = None):
        try:
            payload = dict(data or {})
            if arguments:
                payload["arguments"] = arguments
            if detail:
                payload["output"] = detail
            self.events.publish(RuntimeEvent(
                kind,
                conversation=message.conversation,
                message_id=message.message_id,
                turn_id=turn_id,
                tool_name=tool_name,
                state="completed" if kind == "tool_finished" else ("failed" if kind == "tool_failed" else "running"),
                ok=False if kind == "tool_failed" else (True if kind == "tool_finished" else None),
                detail=detail,
                data=payload,
            ))
        except Exception:
            return

    def _publish_history_page(self, message, turn_id, progress) -> None:
        try:
            self.events.publish(RuntimeEvent(
                "history_page_read",
                conversation=message.conversation,
                message_id=message.message_id,
                turn_id=turn_id,
                tool_name="history_query",
                state="running",
                data={
                    "page": progress.page_number,
                    "page_records": progress.page_records,
                    "collected_records": progress.collected_records,
                    "earliest": self._format_time(progress.earliest),
                    "latest": self._format_time(progress.latest),
                },
            ))
        except Exception:
            return

    def _format_history_section(self, collection, records, position: int, total: int, text: str) -> str:
        header = (
            f"历史范围：{self._format_time(collection.earliest)} 至 {self._format_time(collection.latest)}\n"
            f"记录数：{len(collection.records)} 条"
        )
        section_header = (
            f"第 {position} 段：{self._format_time(records[0].sent_at if records else None)} 至 "
            f"{self._format_time(records[-1].sent_at if records else None)}，{len(records)} 条"
        )
        if total == 1:
            return f"{header}\n以下是总结：\n{text}"
        prefix = f"{header}\n已按模型输入容量分为 {total} 段。\n以下是总结：\n{section_header}" if position == 1 else section_header
        return f"{prefix}\n{text}"

    def _history_stats(self, collection) -> dict[str, object]:
        return {
            "records": len(collection.records),
            "earliest": self._format_time(collection.earliest),
            "latest": self._format_time(collection.latest),
            "pages": collection.pages,
            "missing_details": collection.missing_details,
            "server_end": collection.server_end,
        }

    @staticmethod
    def _format_time(value) -> str:
        if value is None:
            return "无"
        return value.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")
