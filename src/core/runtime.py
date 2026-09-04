from __future__ import annotations

import threading
from dataclasses import dataclass
from dataclasses import replace

from ai.context.manager import ContextManager
from ai.memory.store import ShortTermMemory
from ai.agent.service import AIService
from ai.skills.catalog import SkillCatalog, SkillDefinition
from ai.tools.registry import ToolRegistry
from app.config.schema import AppConfig
from delivery.queue import DeliveryQueue
from history.feature import HistoryFeature, HistoryFilter
from history.providers import InMemoryHistoryProvider
from history.summary import MessageSummaryService
from observability.logger import EventLogger
from policy.engine import PolicyEngine
from policy.keywords import KeywordRouter
from features.phrases import LoveDiaryProvider
from history.tool import HistoryQueryTool
from core.conversation import ConversationStore
from core.contracts import AIRequest, ConversationKey, InboundMessage


@dataclass(frozen=True, slots=True)
class HandleResult:
    status: str
    route: str = ""
    reason: str = ""
    reply: str = ""
    delivery_ids: tuple[str, ...] = ()
    error: str = ""

    def as_dict(self):
        return {"status": self.status, "route": self.route, "reason": self.reason, "reply": self.reply, "delivery_ids": list(self.delivery_ids), "error": self.error}


class BotRuntime:
    """Coordinates the message pipeline for every conversation."""

    def __init__(self, config: AppConfig, *, history=None, ai=None, sender=None, delivery=None, conversations=None, logger=None, scheduler=None, history_feature=None, phrase_provider=None):
        self.config = config
        self.history = history or InMemoryHistoryProvider()
        self.conversations = conversations or ConversationStore()
        self.memory = ShortTermMemory(max_messages=config.runtime.summary_max_messages)
        self.ai = ai or AIService(config.models)
        self.sender = sender
        self.delivery = delivery or DeliveryQueue(config.database_path, max_attempts=config.max_attempts, retry_base_seconds=config.retry_base_seconds)
        self.policy, self.keywords = PolicyEngine(config.policy, bot_id=config.bot_id), KeywordRouter(config.policy)
        self.logger = logger or EventLogger()
        self.scheduler = scheduler
        self.summary = MessageSummaryService(self.history, self.ai, default_days=config.runtime.summary_days_default, max_messages=config.runtime.summary_max_messages)
        self.history_feature = history_feature or HistoryFeature(self.history, self.summary)
        self.skills = SkillCatalog()
        history_tool = HistoryQueryTool(self.history, max_messages=config.runtime.summary_max_messages,
                                        max_chars=config.context_limit * 2)
        self.tools = ToolRegistry((history_tool.definition,))
        self.skills.register(SkillDefinition("history", "查询当前会话历史并生成消息总结。"))
        self.context = ContextManager(self.history, self.memory, budget_tokens=config.context_limit,
                                      max_messages=config.runtime.summary_max_messages)
        self.phrase_provider = phrase_provider or LoveDiaryProvider()
        self._stop_events: dict[ConversationKey, threading.Event] = {}
        self._stop_guard = threading.Lock()

    def start(self, inbound_source):
        inbound_source.subscribe(self.handle)

    def close(self):
        self.delivery.close()

    def _stop_event(self, key):
        with self._stop_guard:
            return self._stop_events.setdefault(key, threading.Event())

    def handle(self, message: InboundMessage):
        self.logger.emit("inbound_received", message_id=message.message_id, conversation=message.conversation.value, message_type=message.message_type, text=message.text)
        if not self.delivery.claim_inbound(message.message_id, message.conversation):
            self.logger.emit("inbound_duplicate", message_id=message.message_id, conversation=message.conversation.value)
            return HandleResult("duplicate", reason="message_already_claimed")
        conversation = self.conversations.get(message.conversation)
        with conversation.lock:
            decision = self.policy.evaluate(message)
            self.logger.emit("policy_decision", message_id=message.message_id, route=decision.route, reason=decision.reason)
            if decision.route == "ignore":
                self.delivery.mark_inbound(message.message_id, "ignored", message.conversation)
                return HandleResult("ignored", decision.route, decision.reason)
            item = conversation.append_inbound(message)
            self.memory.add(item)
            if hasattr(self.history, "add"):
                self.history.add(item)
            match = self.keywords.match(message)
            try:
                if match and match.kind in {"help", "status", "stop", "new", "clear"}:
                    reply, route = self._command_reply(match.kind, message), "command"
                elif match and match.kind == "summary":
                    days, sender_id, sender_name = self._summary_options(match.argument)
                    request = self.summary.build_tool_request(message.conversation, f"{days}天", sender_id=sender_id, sender_name=sender_name)
                    request = replace(request, skill_index=self.skills.index())
                    response = self.ai.generate(request, tools=self.tools,
                                                tool_defaults={"days": days, "sender_id": sender_id, "sender_name": sender_name})
                    self._record_tool_trace(message, response)
                    reply, route = response.text, "summary"
                elif match and match.kind == "phrase":
                    reply, route = self.phrase_provider.fetch(), "phrase"
                elif match and match.kind == "reply":
                    reply, route = match.response, "keyword"
                elif decision.route in {"command", "admin"}:
                    self.delivery.mark_inbound(message.message_id, "ignored", message.conversation)
                    return HandleResult("ignored", decision.route, "unknown_command")
                else:
                    self._stop_event(message.conversation).clear()
                    snapshot = self.context.build(message.conversation, exclude_message_id=message.message_id)
                    request = AIRequest(message.conversation, message, message.text, history=snapshot.messages, attachments=message.attachments, model=self.ai.active_model, skill_index=self.skills.index())
                    response = self.ai.generate(request, tools=self.tools)
                    self._record_tool_trace(message, response)
                    reply, route = response.text, "ai"
                if not reply:
                    self.delivery.mark_inbound(message.message_id, "completed", message.conversation)
                    return HandleResult("completed", route)
                assistant = conversation.append_assistant(f"assistant:{message.message_id}", reply)
                self.memory.add(assistant)
                if hasattr(self.history, "add"):
                    self.history.add(assistant)
                delivery_ids = tuple(self.delivery.enqueue_text(message.conversation, reply, source_message_id=message.message_id, max_chars=self.config.max_reply_chars))
                self.delivery.mark_inbound(message.message_id, "queued", message.conversation)
                self.logger.emit("reply_queued", message_id=message.message_id, conversation=message.conversation.value, route=route, chunk_count=len(delivery_ids), text=reply)
                if self.sender:
                    results = self.delivery.flush(self.sender)
                    if any(result.status == "failed" for result in results):
                        return HandleResult("delivery_failed", route, reply=reply, delivery_ids=delivery_ids, error="发送结果已记录")
                self.delivery.mark_inbound(message.message_id, "completed", message.conversation)
                return HandleResult("completed", route, reply=reply, delivery_ids=delivery_ids)
            except Exception as exc:
                self.delivery.mark_inbound(message.message_id, "failed", message.conversation)
                self.logger.emit("processing_failed", message_id=message.message_id, conversation=message.conversation.value, error=str(exc))
                return HandleResult("failed", decision.route, error=str(exc))

    def _command_reply(self, command, message):
        conversation = self.conversations.get(message.conversation)
        if command == "help":
            return "EhomeBot 命令：/help /status /stop /new /clear /总结 3天"
        if command == "status":
            return f"EhomeBot 运行中\n会话：{message.conversation.value}\n当前模型：{self.ai.active_model}\n待发送：{len(self.delivery.pending())}"
        if command == "stop":
            self._stop_event(message.conversation).set()
            return "已停止当前会话的回复生成。"
        conversation.clear()
        self.memory.clear(message.conversation)
        return "已清空当前会话上下文。" if command == "clear" else "已新建会话并清空当前上下文。"

    def _record_tool_trace(self, message, response):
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

    def _summary_options(self, argument):
        days = self.summary.parse_days(argument)
        sender_id, sender_name = "", ""
        for token in (argument or "").split():
            if token.startswith("sender="):
                sender_id = token.split("=", 1)[1]
            elif token.startswith("@"):
                sender_name = token[1:]
        return days, sender_id, sender_name

    def flush(self):
        return self.delivery.flush(self.sender) if self.sender else []

    def run_scheduled(self):
        if not self.scheduler:
            return []
        return self.scheduler.run_due(lambda conversation, text, **kwargs: self.delivery.enqueue_text(conversation, text, max_chars=self.config.max_reply_chars, **kwargs))
