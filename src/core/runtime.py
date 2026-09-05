from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime
from collections.abc import Mapping
from zoneinfo import ZoneInfo

from ai.agent.service import AIService
from ai.context.manager import ContextManager
from ai.memory.store import ShortTermMemory
from ai.prompt.builder import PromptBuilder
from ai.skills.catalog import SkillCatalog, SkillDefinition
from ai.tools.registry import ToolRegistry
from app.config.schema import AppConfig
from core.contracts import AIRequest, ConversationKey, MessageEvent
from core.conversation import ConversationStore
from core.errors import AIError
from core.turns import TurnRegistry
from delivery.queue import DeliveryQueue
from features.content import ContentProviderError
from features.registry import EntertainmentRegistry
from history.feature import HistoryFeature
from history.providers import InMemoryHistoryProvider
from history.summary import MessageSummaryService
from history.tool import HistoryQueryTool
from observability.logger import EventLogger
from policy.engine import PolicyEngine
from policy.keywords import KeywordMatch, KeywordRouter
from scheduler.service import Scheduler
from scheduler.tools import ScheduleToolset


@dataclass(frozen=True, slots=True)
class HandleResult:
    status: str
    route: str = ""
    reason: str = ""
    reply: str = ""
    delivery_ids: tuple[str, ...] = ()
    error: str = ""

    def as_dict(self):
        return {
            "status": self.status,
            "route": self.route,
            "reason": self.reason,
            "reply": self.reply,
            "delivery_ids": list(self.delivery_ids),
            "error": self.error,
        }


class BotRuntime:
    """Coordinates policy, context, AI and delivery for isolated conversations."""

    def __init__(
        self,
        config: AppConfig,
        *,
        history=None,
        ai=None,
        sender=None,
        delivery=None,
        conversations=None,
        logger=None,
        scheduler=None,
        history_feature=None,
        entertainment=None,
        activity=None,
        conversation_names: Mapping[str, str] | None = None,
        mirror_conversation: ConversationKey | None = None,
        bot_name: str = "",
    ):
        self.config = config
        self.history = history or InMemoryHistoryProvider()
        self.conversations = conversations or ConversationStore()
        self.memory = ShortTermMemory(max_messages=config.runtime.short_memory_messages)
        self.ai = ai or AIService(config.models)
        self.sender = sender
        self.delivery = delivery or DeliveryQueue(
            config.database_path,
            max_attempts=config.max_attempts,
            retry_base_seconds=config.retry_base_seconds,
        )
        self.policy = PolicyEngine(config.policy)
        self.entertainment = entertainment or EntertainmentRegistry.default()
        self.keywords = KeywordRouter(config.policy, entertainment_routes=self.entertainment.keyword_routes)
        self.logger = logger or EventLogger()
        self.activity = activity
        self.conversation_names = {
            str(key): str(value).strip()
            for key, value in (conversation_names or {}).items()
            if str(value).strip()
        }
        self.mirror_conversation = mirror_conversation
        self.bot_name = str(bot_name or "").strip()
        self.scheduler = scheduler if scheduler is not None else Scheduler(config.database_path)
        self.turns = TurnRegistry()
        self.prompts = PromptBuilder(config.models.prompt)
        self.summary = MessageSummaryService(
            self.history,
            self.ai,
            default_days=config.runtime.summary_days_default,
            max_messages=config.runtime.summary_max_messages,
            prompts=self.prompts,
        )
        self.history_feature = history_feature or HistoryFeature(self.history, self.summary)
        self.skills = SkillCatalog()
        history_tool = HistoryQueryTool(
            self.history,
            max_messages=config.runtime.summary_max_messages,
            max_chars=config.context_limit * 2,
        )
        self.history_tools = ToolRegistry((history_tool.definition,))
        self.schedule_tools = ToolRegistry(ScheduleToolset(self.scheduler).definitions)
        self.skills.register(SkillDefinition("history", "查询当前会话历史并生成消息总结。"))
        self.skills.register(SkillDefinition("scheduler", "使用自然语言创建、查看和删除当前会话的持久提醒。"))
        self.context = ContextManager(
            self.history,
            self.memory,
            budget_tokens=config.context_limit,
            history_limit=config.runtime.recent_history_messages,
            memory_limit=config.runtime.recent_history_messages,
            max_context_messages=config.runtime.recent_history_messages,
        )

    def start(self, message_source):
        message_source.subscribe(self.handle)

    def cancel_active(self) -> None:
        self.turns.cancel_all()

    def close(self):
        self.cancel_active()
        self.scheduler.close()
        self.delivery.close()

    def handle(self, message: MessageEvent) -> HandleResult:
        self.logger.emit(
            "message_received",
            message_id=message.message_id,
            conversation=message.conversation.value,
            message_type=message.message_type,
            direction=message.direction,
            origin=message.origin,
            text=message.text,
        )
        if not self.delivery.claim_inbound(message.message_id, message.conversation):
            self.logger.emit("message_duplicate", message_id=message.message_id, conversation=message.conversation.value)
            return HandleResult("duplicate", reason="message_already_claimed")

        decision = self.policy.evaluate(message)
        match = self.keywords.match(message)
        self.logger.emit(
            "policy_decision",
            message_id=message.message_id,
            route=decision.route,
            reason=decision.reason,
            keyword=match.kind if match else "",
        )
        if message.origin == "remote" and decision.reason != "not_whitelisted":
            self._mirror_inbound(message)
        if decision.route == "ignore":
            return self._finish_ignored(message, decision.reason)
        if message.origin == "operator" and match is None:
            return self._finish_ignored(message, "operator_non_command")
        if decision.route == "command" and match is None:
            return self._finish_ignored(message, "unknown_command")

        if match and match.kind == "stop":
            stopped = self.turns.cancel(message.conversation)
            self._activity("turn_stop_requested", message=message, stopped=stopped)
            reply = "已停止当前会话的回复生成。" if stopped else "当前会话没有正在生成的回复。"
            return self._deliver_reply(message, reply, "command", record_context=False)
        if match and match.kind == "help":
            return self._deliver_reply(message, self._command_reply("help", message), "command", record_context=False)
        if match and match.kind == "status":
            return self._deliver_reply(message, self._command_reply("status", message), "command", record_context=False)
        if match and match.kind == "clear":
            self.turns.cancel(message.conversation)
            conversation = self.conversations.get(message.conversation)
            with conversation.lock:
                conversation.clear()
                self.memory.clear(message.conversation)
            return self._deliver_reply(message, "已清空当前会话上下文。", "command", record_context=False)
        if match and match.kind == "work" and not match.argument:
            return self._deliver_reply(
                message,
                "用法：定时任务 <自然语言>，例如：定时任务 今天下午五点提醒我提交报告。",
                "command",
                record_context=False,
            )
        if match and match.kind == "work":
            management_reply = self._handle_schedule_management(message, match.argument)
            if management_reply is not None:
                return self._deliver_reply(message, management_reply, "command", record_context=False)

        conversation = self.conversations.get(message.conversation)
        with conversation.lock:
            processing_message = self._message_for_ai(message)
            if message.origin == "remote":
                item = conversation.append_remote(processing_message)
                self.memory.add(item)
                if hasattr(self.history, "add"):
                    self.history.add(item)

            if match and match.kind == "reply":
                return self._deliver_reply(message, match.response, "keyword")

            route = self._route(match)
            turn = self.turns.begin(message.conversation)
            self._activity("processing_started", message=message, route=route)
            try:
                reply = self._generate(processing_message, match, turn.cancelled)
                if turn.cancelled.is_set():
                    return self._finish_cancelled(message, route)
                return self._deliver_reply(message, reply, route)
            except ContentProviderError as exc:
                if turn.cancelled.is_set():
                    return self._finish_cancelled(message, route)
                self.logger.emit(
                    "content_source_failed",
                    message_id=message.message_id,
                    conversation=message.conversation.value,
                    route=route,
                    error=str(exc),
                )
                self._activity("processing_failed", message=message, route=route, error=str(exc))
                return self._deliver_reply(message, str(exc), route, record_context=False)
            except AIError as exc:
                if exc.code == "cancelled" or turn.cancelled.is_set():
                    return self._finish_cancelled(message, route)
                return self._finish_failed(message, decision.route, exc)
            except Exception as exc:
                if turn.cancelled.is_set():
                    return self._finish_cancelled(message, route)
                return self._finish_failed(message, decision.route, exc)
            finally:
                self.turns.finish(turn)

    def _generate(self, message: MessageEvent, match: KeywordMatch | None, cancel_event) -> str:
        if match and match.kind == "summary":
            days, sender_id, sender_name = self._summary_options(match.argument)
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
            )
            self._record_tool_trace(message, response)
            if not any(trace.ok and trace.name == "history_query" for trace in response.tool_trace):
                raise AIError("history_tool_required", "模型没有成功执行历史查询工具", retryable=False)
            return response.text
        if match and match.kind == "work":
            timezone_name = "Asia/Shanghai"
            now = datetime.now(ZoneInfo(timezone_name)).isoformat(timespec="seconds")
            request = AIRequest(
                message.conversation,
                message,
                self.prompts.work_request(match.argument, now=now, timezone=timezone_name),
                model=self.ai.active_model,
                purpose="work",
                skill_index=self.skills.index(),
            )
            response = self.ai.generate(
                request,
                tools=self.schedule_tools,
                tool_defaults={"owner_name": self._initiator_name(message)},
                cancel_event=cancel_event,
            )
            self._record_tool_trace(message, response)
            successful_tools = [trace for trace in response.tool_trace if trace.ok and trace.name.startswith("schedule_")]
            if not successful_tools:
                raise AIError("schedule_tool_required", "模型没有成功执行日程工具", retryable=False)
            return response.text or "日程操作已完成。"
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
        response = self.ai.generate(request, tools=self.history_tools, cancel_event=cancel_event)
        self._record_tool_trace(message, response)
        return response.text

    def _route(self, match: KeywordMatch | None) -> str:
        if match and match.kind == "summary":
            return "summary"
        if match and self.entertainment.has_route(match.kind):
            return match.kind
        if match and match.kind == "work":
            return "work"
        return "ai"

    def _handle_schedule_management(self, message: MessageEvent, argument: str) -> str | None:
        command = argument.strip()
        if command == "查看我的任务":
            return self._format_schedule_list(message.conversation, owner_name=self._initiator_name(message))
        if command.startswith("取消任务"):
            task_id = command.removeprefix("取消任务").strip()
            if not task_id:
                return "用法：定时任务 取消任务 <任务ID>"
            if self.scheduler.delete(message.conversation, task_id):
                return f"已取消定时任务。任务ID：{task_id}"
            return f"当前会话没有这个任务。任务ID：{task_id}"
        return None

    def _format_schedule_list(self, conversation: ConversationKey, *, owner_name: str = "") -> str:
        tasks = self.scheduler.list(conversation)
        display_name = owner_name.strip() or self._conversation_name(conversation)
        if not tasks:
            return f"{display_name}，您当前没有定时任务。"
        lines = [f"{display_name}，您当前有{len(tasks)}个任务：", ""]
        for index, task in enumerate(tasks, start=1):
            lines.extend(
                (
                    f"第{index}个任务：",
                    f"任务名称：{task.name}",
                    f"提醒内容：{task.reminder_text}",
                    f"执行时间：{self._format_task_time(task)}",
                    f"任务ID：{task.task_id}",
                    "",
                )
            )
        lines.append("如果需要删除某个任务，请告诉我任务ID。")
        return "\n".join(lines).rstrip()

    @staticmethod
    def _format_task_time(task) -> str:
        if task.next_run_at is None:
            return "无下一次执行时间"
        timezone_name = task.timezone or "Asia/Shanghai"
        local_time = task.next_run_at.astimezone(ZoneInfo(timezone_name))
        zone_label = "北京时间" if timezone_name == "Asia/Shanghai" else timezone_name
        return f"{local_time:%Y-%m-%d %H:%M:%S}（{zone_label}）"

    def _conversation_name(self, conversation: ConversationKey) -> str:
        return self.conversation_names.get(conversation.value) or conversation.conversation_id

    def _initiator_name(self, message: MessageEvent) -> str:
        """Resolve the identity that owns a command-created task."""
        if message.origin == "operator" and self.bot_name:
            return self.bot_name
        return message.sender_name.strip() or message.sender_id or self._conversation_name(message.conversation)

    def _message_for_ai(self, message: MessageEvent) -> MessageEvent:
        if (
            message.origin != "remote"
            or message.conversation.conversation_type != "group"
            or not message.mentioned_bot
            or not self.bot_name
        ):
            return message
        prefix = re.compile(rf"^\s*[@＠]\s*{re.escape(self.bot_name)}", re.IGNORECASE)
        match = prefix.match(message.text)
        if match is None:
            return message
        text = message.text[match.end():].lstrip(" \t\r\n,，:：、")
        return replace(message, text=text or "（仅@机器人）")

    def _mirror_inbound(self, message: MessageEvent) -> None:
        target = self.mirror_conversation
        if target is None or target == message.conversation:
            return
        try:
            sender = message.sender_name.strip() or message.sender_id or "未知联系人"
            local_time = message.sent_at.astimezone(ZoneInfo("Asia/Shanghai"))
            content = message.text.strip() or f"[{message.message_type}消息]"
            conversation_name = self._conversation_name(message.conversation)
            if message.conversation.conversation_type == "group":
                location = f"群聊{conversation_name}中，"
            else:
                location = ""
            text = (
                f"EHOMEBOT 消息同步：{location}{sender}于"
                f"{local_time:%Y-%m-%d %H:%M:%S}（北京时间）发来消息：{content}"
            )
            source_id = f"mirror:{message.conversation.value}:{message.message_id}"
            delivery_ids = self.delivery.enqueue_text(
                target,
                text,
                source_message_id=source_id,
                max_chars=self.config.max_reply_chars,
            )
            self.logger.emit(
                "message_mirrored",
                message_id=message.message_id,
                source_conversation=message.conversation.value,
                target_conversation=target.value,
                text=text,
                chunk_count=len(delivery_ids),
            )
            self._activity(
                "message_mirrored",
                message=message,
                target=target,
                text=text,
                chunk_count=len(delivery_ids),
            )
            if self.sender:
                results = self.delivery.flush(self.sender, conversation=target)
                for result in results:
                    self._activity("delivery_settled", conversation=target, result=result)
        except Exception as exc:
            self.logger.emit(
                "message_mirror_failed",
                message_id=message.message_id,
                source_conversation=message.conversation.value,
                target_conversation=target.value,
                error=str(exc),
            )

    def _deliver_reply(self, message: MessageEvent, reply: str, route: str, *, record_context: bool = True) -> HandleResult:
        if not reply:
            self.delivery.mark_inbound(message.message_id, "completed", message.conversation)
            return HandleResult("completed", route)
        delivered_reply = self._format_reply(reply, route)
        if record_context:
            assistant = self.conversations.get(message.conversation).append_assistant(
                f"assistant:{message.message_id}",
                reply,
            )
            self.memory.add(assistant)
            if hasattr(self.history, "add"):
                self.history.add(assistant)
        delivery_ids = tuple(
            self.delivery.enqueue_text(
                message.conversation,
                delivered_reply,
                source_message_id=message.message_id,
                max_chars=self.config.max_reply_chars,
            )
        )
        self.delivery.mark_inbound(message.message_id, "queued", message.conversation)
        self.logger.emit(
            "reply_queued",
            message_id=message.message_id,
            conversation=message.conversation.value,
            route=route,
            chunk_count=len(delivery_ids),
            text=delivered_reply,
        )
        self._activity(
            "reply_generated",
            message=message,
            reply=delivered_reply,
            route=route,
            chunk_count=len(delivery_ids),
        )
        if self.sender:
            results = self.delivery.flush(self.sender, conversation=message.conversation)
            for result in results:
                self._activity("delivery_settled", conversation=message.conversation, result=result)
            current_results = [result for result in results if result.delivery_id in delivery_ids]
            if any(result.status == "failed" for result in current_results):
                return HandleResult(
                    "delivery_failed",
                    route,
                    reply=delivered_reply,
                    delivery_ids=delivery_ids,
                    error="发送结果已记录",
                )
        self.delivery.mark_inbound(message.message_id, "completed", message.conversation)
        return HandleResult("completed", route, reply=delivered_reply, delivery_ids=delivery_ids)

    def _format_reply(self, reply: str, route: str) -> str:
        """Apply presentation-only prefixes at the final delivery boundary."""
        if route != "ai":
            return reply
        prefix = self.config.runtime.ai_reply_prefix.strip()
        return f"{prefix}\n{reply}" if prefix else reply

    def _finish_ignored(self, message: MessageEvent, reason: str) -> HandleResult:
        self.delivery.mark_inbound(message.message_id, "ignored", message.conversation)
        self._activity("message_ignored", message=message, reason=reason)
        return HandleResult("ignored", "ignore", reason)

    def _finish_cancelled(self, message: MessageEvent, route: str) -> HandleResult:
        self.delivery.mark_inbound(message.message_id, "cancelled", message.conversation)
        self.logger.emit("processing_cancelled", message_id=message.message_id, conversation=message.conversation.value)
        self._activity("processing_cancelled", message=message, route=route)
        return HandleResult("cancelled", route, reason="stop_requested")

    def _finish_failed(self, message: MessageEvent, route: str, exc: Exception) -> HandleResult:
        self.delivery.mark_inbound(message.message_id, "failed", message.conversation)
        self.logger.emit(
            "processing_failed",
            message_id=message.message_id,
            conversation=message.conversation.value,
            error=str(exc),
        )
        self._activity("processing_failed", message=message, route=route, error=str(exc))
        return HandleResult("failed", route, error=str(exc))

    def _activity(self, event: str, **fields) -> None:
        if self.activity:
            try:
                self.activity(event, **fields)
            except Exception:
                pass

    def _command_reply(self, command: str, message: MessageEvent) -> str:
        if command == "help":
            entertainment_help = "\n".join(self.entertainment.help_lines)
            return (
            "欢迎使用EHOMEBOT：\n\n"
            "基本功能：\n"
            "查看菜单：/help\n"
            "查看运行状态：/status\n"
            "停止当前回复：/stop\n"
            "清空上下文：/clear\n"
            "\n"
            "消息总结功能：\n"
            "总结 X天\n"
            "总结 全部\n"
            "\n"
            "定时任务功能：\n"
            "创建任务：定时任务 <自然语言>\n"
            "查看任务：定时任务 查看我的任务\n"
            "取消任务：定时任务 取消任务 <任务ID>\n"
            "\n"
            "娱乐功能：\n"
            f"{entertainment_help}"
            )
        return (
            "EhomeBot 运行中\n"
            f"会话：{message.conversation.value}\n"
            "模型服务：可用\n"
            f"正在生成：{'是' if self.turns.active(message.conversation) else '否'}\n"
            f"当前会话日程：{len(self.scheduler.list(message.conversation))}\n"
            f"待发送：{len(self.delivery.pending())}"
        )

    def _record_tool_trace(self, message: MessageEvent, response) -> None:
        for trace in response.tool_trace:
            self.logger.emit(
                "tool_result",
                message_id=message.message_id,
                conversation=message.conversation.value,
                tool=trace.name,
                call_id=trace.call_id,
                ok=trace.ok,
                output=trace.output,
            )
            self._activity("tool_settled", message=message, trace=trace)

    def _summary_options(self, argument: str):
        days = self.summary.parse_days(argument)
        sender_id, sender_name = "", ""
        for token in (argument or "").split():
            if token.startswith("sender="):
                sender_id = token.split("=", 1)[1]
            elif token.startswith("@"):
                sender_name = token[1:]
        return days, sender_id, sender_name

    def flush(self):
        results = self.delivery.flush(self.sender) if self.sender else []
        for result in results:
            self._activity("delivery_settled", result=result)
        return results

    def run_scheduled(self):
        self.scheduler.claim_due()
        emitted = []
        for trigger in self.scheduler.pending_triggers():
            prefix = self.config.runtime.scheduled_message_prefix.strip()
            owner = trigger.owner_name or self._conversation_name(trigger.conversation)
            text = f"{prefix}（{owner}）：{trigger.reminder_text}" if prefix else trigger.reminder_text
            delivery_ids = self.delivery.enqueue_text(
                trigger.conversation,
                text,
                max_chars=self.config.max_reply_chars,
                scheduled=True,
                source_message_id=trigger.delivery_source_id,
            )
            self.scheduler.mark_enqueued(trigger.trigger_id)
            emitted.append(trigger.trigger_id)
            self._activity(
                "scheduled_queued",
                conversation=trigger.conversation,
                text=trigger.reminder_text,
                trigger=trigger,
                chunk_count=len(delivery_ids),
            )
        if self.sender:
            for result in self.delivery.flush(self.sender):
                self._activity("delivery_settled", result=result)
        return emitted
