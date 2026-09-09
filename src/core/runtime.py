from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from collections.abc import Iterable, Mapping
from zoneinfo import ZoneInfo

from ai.agent.service import AIService
from ai.tools.registry import ToolRegistry
from ai.tools.general import definitions as general_tool_definitions
from ai.tools.skill import definition as skill_tool_definition
from ai.tools.web import definitions as web_tool_definitions
from app.config.schema import AppConfig
from core.contracts import CanonicalMessage, ConversationKey, RuntimeEvent, RuntimeEventSink
from core.ai_dispatch import RuntimeAIGenerator
from core.conversation import ConversationStore
from core.errors import AIError
from core.turns import TurnRegistry
from delivery.queue import DeliveryQueue
from features.content import ContentProviderError
from features.qinghua import QinghuaProvider
from features.registry import EntertainmentRegistry
from history.contracts import EmptyHistoryProvider
from history.features import CloudHistoryFeatures
from history.tools import HistoryToolset
from observability.logger import EventLogger
from policy.engine import PolicyEngine
from policy.keywords import KeywordMatch, KeywordRouter
from universal_query.client import UniversalQueryClient, UniversalQueryError
from universal_query.formatter import (
    format_lock_approval_failure,
    format_lock_approval_result,
    format_lock_options,
    format_lock_result,
    format_result,
    lock_result_remark,
    lock_submission_state,
)
from universal_query.parser import UniversalQueryParseError, UniversalQueryParser
from universal_query.roster import CrewRoster, CrewRosterError


@dataclass(frozen=True, slots=True)
class HandleResult:
    status: str
    route: str = ""
    reason: str = ""
    replies: tuple[str, ...] = ()
    delivery_ids: tuple[str, ...] = ()
    error: str = ""

    def as_dict(self):
        return {
            "status": self.status,
            "route": self.route,
            "reason": self.reason,
            "replies": list(self.replies),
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
        event_sink: RuntimeEventSink | None = None,
        entertainment=None,
        qinghua_provider=None,
        universal_query_client=None,
        crew_roster=None,
        history_features=None,
        conversation_names: Mapping[str, str] | None = None,
        mirror_conversation: ConversationKey | None = None,
        bot_name: str = "",
    ):
        self.config = config
        self.history = history or EmptyHistoryProvider()
        self.conversations = conversations or ConversationStore()
        self.ai = ai or AIService(
            config.models,
            database_path=config.database_path,
            max_input_tokens=config.context_limit,
        )
        self.sender = sender
        self.delivery = delivery or DeliveryQueue(
            config.database_path,
            max_attempts=config.max_attempts,
            retry_base_seconds=config.retry_base_seconds,
        )
        self.entertainment = entertainment or EntertainmentRegistry.default()
        self.qinghua_provider = qinghua_provider or QinghuaProvider()
        self.universal_query = universal_query_client or UniversalQueryClient(
            config.runtime.universal_query_base_url,
            timeout_seconds=config.runtime.universal_query_timeout_seconds,
            poll_seconds=config.runtime.universal_query_poll_seconds,
            poll_timeout_seconds=config.runtime.universal_query_poll_timeout_seconds,
        )
        self.crew_roster = crew_roster or CrewRoster(config.runtime.crew_roster_path)
        self.history_features = history_features or CloudHistoryFeatures(
            self.history,
            stats_days=config.runtime.group_stats_days,
        )
        self.policy = PolicyEngine(config.policy)
        self.keywords = KeywordRouter(config.policy, entertainment_routes=self.entertainment.keyword_routes)
        self.events = event_sink or EventLogger()
        self.conversation_names = {
            str(key): str(value).strip()
            for key, value in (conversation_names or {}).items()
            if str(value).strip()
        }
        self.mirror_conversation = mirror_conversation
        self.bot_name = str(bot_name or "").strip()
        self.ai_available = True
        self.ai_unavailable_reason = ""
        self.turns = TurnRegistry()
        history_tools = (
            HistoryToolset(
                self.history,
                config.database_path.parent / "exports",
                max_result_chars=config.context_limit * 2,
            )
            if config.runtime.history_enabled
            else None
        )
        self.tools = ToolRegistry((
            *general_tool_definitions(),
            *web_tool_definitions(),
            skill_tool_definition(self.ai.skills),
            *(history_tools.definitions if history_tools else ()),
        ))
        self.ai_generator = RuntimeAIGenerator(
            ai=self.ai,
            entertainment=self.entertainment,
            tools=self.tools,
            history_tools=history_tools,
            event_sink=self,
        )

    def start(self, message_source):
        message_source.subscribe(self.handle)

    def cancel_active(self) -> None:
        self.turns.cancel_all()

    def set_ai_availability(self, available: bool, reason: str = "") -> None:
        self.ai_available = bool(available)
        self.ai_unavailable_reason = str(reason or "").strip()

    def close(self):
        self.cancel_active()
        self.delivery.close()
        self.ai.close()

    def handle(self, message: CanonicalMessage) -> HandleResult:
        """Handle one canonical message and publish one terminal result event."""
        try:
            result = self._handle(message)
        except Exception as exc:
            self._publish(
                "message_completed",
                message=message,
                state="failed",
                ok=False,
                detail=str(exc),
                data={"status": "failed", "error": str(exc)},
            )
            raise
        self._publish(
            "message_completed",
            message=message,
            route=result.route,
            state=result.status,
            ok=result.status in {"completed", "ignored", "duplicate"},
            detail=result.reason or result.error,
            data={
                "status": result.status,
                "reason": result.reason,
                "delivery_ids": list(result.delivery_ids),
                "error": result.error,
            },
        )
        return result

    def _handle(self, message: CanonicalMessage) -> HandleResult:
        self._publish(
            "message_received",
            message=message,
            text=message.text,
            data={
                "message_type": message.message_type,
                "direction": message.direction,
                "origin": message.origin,
                "sender_id": message.actor.actor_id,
                "sender_name": message.actor.display_name,
                "mentioned_bot": message.mentioned_bot,
            },
        )
        if not self.delivery.claim_inbound(message.message_id, message.conversation):
            self._publish("message_duplicate", message=message)
            return HandleResult("duplicate", reason="message_already_claimed")

        if message.origin != "automation" and _message_type(message.message_type) == 50:
            return self._handle_recall(message)

        match = self.keywords.match(message)
        fixed_keyword = bool(match and (
            match.kind in {"reply", "group_activity_desc", "group_activity_asc"}
            or match.kind == "universal_query"
            or (match.kind == "summary" and not self.config.runtime.history_enabled)
            or self.entertainment.has_route(match.kind)
        ))
        decision = self.policy.evaluate(message, fixed_keyword=fixed_keyword)
        self._publish(
            "policy_decision",
            message=message,
            route=decision.route,
            data={"reason": decision.reason, "keyword": match.kind if match else ""},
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
            self._publish("turn_stop_requested", message=message, state="requested" if stopped else "idle", data={"stopped": stopped})
            reply = "已停止当前会话的回复生成。" if stopped else "当前会话没有正在生成的回复。"
            return self._deliver_replies(message, (reply,), "command")
        if match and match.kind == "help":
            return self._deliver_replies(message, (self._command_reply("help", message),), "command")
        if match and match.kind == "status":
            return self._deliver_replies(message, (self._command_reply("status", message),), "command")
        if match and match.kind == "clear":
            self.turns.cancel(message.conversation)
            conversation = self.conversations.get(message.conversation)
            with conversation.lock:
                self.ai.clear(message.conversation)
            return self._deliver_replies(message, ("已清空当前会话上下文。",), "command")
        if match and match.kind == "universal_query":
            return self._handle_universal_query(message, match.argument)
        if match and match.kind == "summary" and not self.config.runtime.history_enabled:
            return self._deliver_replies(message, ("历史功能已关闭。",), "summary")
        if match and match.kind in {"group_activity_desc", "group_activity_asc"}:
            if not self.config.runtime.history_enabled:
                return self._deliver_replies(message, ("历史功能已关闭。",), "group_activity")
            if message.conversation.conversation_type != "group":
                return self._deliver_replies(message, ("龙王榜和潜水榜只支持群聊。",), "group_activity")
            conversation = self.conversations.get(message.conversation)
            with conversation.lock:
                try:
                    reply = self.history_features.activity_report(
                        message.conversation,
                        descending=match.kind == "group_activity_desc",
                        exclude_message_id=message.message_id,
                    )
                except Exception as exc:
                    self._publish(
                        "group_activity_failed",
                        message=message,
                        route="group_activity",
                        state="failed",
                        detail=str(exc),
                    )
                    reply = "群聊发言统计服务暂时不可用，发送“菜单”查看所有功能。"
            return self._deliver_replies(message, (reply,), "group_activity")
        route = self._route(match)
        if match and self.entertainment.has_route(match.kind) and not self.config.runtime.entertainment_enabled:
            return self._deliver_replies(message, ("娱乐功能已关闭。",), match.kind)
        if not self.ai_available and route in {"ai", "summary"}:
            return self._deliver_replies(message, ("AI服务暂时不可用，发送“菜单”查看所有功能。",), route)

        conversation = self.conversations.get(message.conversation)
        with conversation.lock:
            processing_message = self._message_for_ai(message)

            if match and match.kind == "reply":
                return self._deliver_replies(message, (match.response,), "keyword")

            turn = self.turns.begin(message.conversation)
            self._publish("processing_started", message=message, route=route, state="running", turn_id=turn.turn_id)
            if route == "ai":
                self._deliver_progress_notice(
                    message.conversation,
                    message.message_id,
                    self.config.runtime.ai_thinking_notice,
                    notice_key="thinking",
                )
            try:
                return self._deliver_replies(
                    message,
                    self.ai_generator.generate_replies(
                        processing_message,
                        match,
                        cancel_event=turn.cancelled,
                        turn_id=turn.turn_id,
                    ),
                    route,
                    turn_id=turn.turn_id,
                    cancel_event=turn.cancelled,
                )
            except ContentProviderError as exc:
                if turn.cancelled.is_set():
                    return self._finish_cancelled(message, route, turn_id=turn.turn_id)
                self._publish("content_source_failed", message=message, route=route, state="failed", detail=str(exc), turn_id=turn.turn_id)
                self._publish("processing_failed", message=message, route=route, state="failed", detail=str(exc), turn_id=turn.turn_id)
                return self._deliver_replies(message, (_with_service_menu_hint(str(exc)),), route, turn_id=turn.turn_id)
            except AIError as exc:
                if exc.code == "cancelled" or turn.cancelled.is_set():
                    return self._finish_cancelled(message, route, turn_id=turn.turn_id)
                if exc.code == "history_query_failed":
                    return self._deliver_replies(message, ("历史查询服务暂时不可用，发送“菜单”查看所有功能。",), route, turn_id=turn.turn_id)
                self._publish("processing_failed", message=message, route=route, state="failed", detail=str(exc), turn_id=turn.turn_id)
                return self._deliver_replies(message, ("AI服务暂时不可用，发送“菜单”查看所有功能。",), route, turn_id=turn.turn_id)
            except Exception as exc:
                if turn.cancelled.is_set():
                    return self._finish_cancelled(message, route, turn_id=turn.turn_id)
                return self._finish_failed(message, route, exc, turn_id=turn.turn_id)
            finally:
                self.turns.finish(turn)

    def _handle_recall(self, message: CanonicalMessage) -> HandleResult:
        route = "anti_recall"
        if not self.policy.is_allowlisted(message):
            self._publish(
                "policy_decision",
                message=message,
                route="ignore",
                data={"reason": "not_whitelisted", "keyword": ""},
            )
            return self._finish_ignored(message, "not_whitelisted")
        if not self.config.runtime.anti_recall_enabled:
            self._publish(
                "policy_decision",
                message=message,
                route="ignore",
                data={"reason": "anti_recall_disabled", "keyword": ""},
            )
            return self._finish_ignored(message, "anti_recall_disabled")
        self._publish(
            "policy_decision",
            message=message,
            route=route,
            data={"reason": "anti_recall_enabled", "keyword": ""},
        )
        conversation = self.conversations.get(message.conversation)
        with conversation.lock:
            try:
                recovered = self.history_features.recover_recall(message)
            except Exception as exc:
                self._publish(
                    "anti_recall_failed",
                    message=message,
                    route=route,
                    state="failed",
                    detail=str(exc),
                )
                self.delivery.mark_inbound(message.message_id, "failed", message.conversation)
                return HandleResult(
                    "failed",
                    route,
                    error="云端撤回原文回查失败",
                )
        if recovered is None:
            return self._finish_ignored(message, "recall_source_unavailable")
        self._publish(
            "anti_recall_recovered",
            message=message,
            route=route,
            state="recovered",
            data={
                "source_message_id": recovered.source_message_id,
                "source_message_type": recovered.source_message_type,
                "source_sender_id": recovered.sender_id,
                "cloud_recall_message_id": recovered.recall_message_id,
            },
        )
        notice_result = self._deliver_replies(message, (recovered.notice,), route)
        if notice_result.status != "completed":
            return notice_result
        try:
            qinghua = self.qinghua_provider.fetch()
        except Exception as exc:
            self._publish(
                "anti_recall_followup_failed",
                message=message,
                route=route,
                state="failed",
                detail=str(exc),
                data={"followup": "qinghua"},
            )
            return notice_result
        followup_result = self._deliver_replies(
            message,
            (qinghua,),
            "anti_recall_qinghua",
            reply_position_start=2,
        )
        return HandleResult(
            followup_result.status,
            route,
            reason=followup_result.reason,
            replies=notice_result.replies + followup_result.replies,
            delivery_ids=notice_result.delivery_ids + followup_result.delivery_ids,
            error=followup_result.error or notice_result.error,
        )

    def _handle_universal_query(self, message: CanonicalMessage, text: str) -> HandleResult:
        route = "universal_query"
        if not self.config.runtime.universal_query_enabled:
            return self._deliver_replies(message, ("万能查询功能已关闭。",), route)
        try:
            command = UniversalQueryParser.parse(text)
            parameters = dict(command.parameters)
            staff_name = ""
            if command.kind in {"flight_stats", "background", "lock_submit"}:
                staff_name = str(parameters.pop("staff_name"))
                staff_number = self.crew_roster.resolve(staff_name)
                parameters["staffnum" if command.kind == "lock_submit" else "staffNum"] = staff_number
            system_id = "caac-fsop" if command.kind == "caac_count" else "flight-portal"
            self.universal_query.require_session(system_id)
            self._deliver_progress_notice(
                message.conversation,
                message.message_id,
                "CAAC凭据有效，正在查询。" if system_id == "caac-fsop" else "飞行门户凭据有效，正在查询。",
                notice_key=f"universal-query:{system_id}",
            )
            if command.kind == "lock_types":
                reply = format_lock_options(self.universal_query.options("lock-types"))
            elif command.kind == "lock_submit":
                options = self.universal_query.options("lock-types")
                selected = _find_lock_option(options, str(parameters["lock_label"]))
                if selected is None:
                    return self._deliver_replies(
                        message,
                        ("未找到锁班类型“{}”。\n\n{}".format(
                            parameters["lock_label"], format_lock_options(options)
                        ),),
                        route,
                    )
                start = str(parameters["start_date"])
                end = str(parameters["end_date"])
                request_parameters = {
                    "staffnum": parameters["staffnum"],
                    "lockType": str(selected.get("value") or ""),
                    "lockTimeType": "1",
                    "startDt": f"{start} 08:59",
                    "endDt": f"{end} 19:59",
                }
                if parameters.get("lockRemark"):
                    request_parameters["lockRemark"] = parameters["lockRemark"]
                submit_result = self.universal_query.execute("lock-entry.submit", request_parameters)
                submit_reply = format_lock_result(
                    submit_result,
                    staff_name=staff_name,
                    lock_label=str(parameters["lock_label"]),
                    start_date=start,
                    end_date=end,
                )
                if lock_submission_state(submit_result) != "pending":
                    return self._deliver_replies(message, (submit_reply,), route)
                remark = lock_result_remark(submit_result)
                approval_parameters = dict(request_parameters)
                if remark:
                    approval_parameters["lockRemark"] = remark
                try:
                    approval_result = self.universal_query.execute(
                        "lock-entry.approve-pending",
                        approval_parameters,
                    )
                except UniversalQueryError as exc:
                    approval_reply = format_lock_approval_failure(str(exc), remark=remark)
                except Exception:
                    approval_reply = format_lock_approval_failure(
                        "万能查询服务暂时不可用，发送“菜单”查看所有功能。",
                        remark=remark,
                    )
                else:
                    approval_reply = format_lock_approval_result(
                        approval_result,
                        staff_name=staff_name,
                        lock_label=str(parameters["lock_label"]),
                        start_date=start,
                        end_date=end,
                        remark=remark,
                    )
                return self._deliver_replies(message, (submit_reply, approval_reply), route)
            else:
                operation, request_parameters = _universal_operation(command.kind, parameters)
                result = self.universal_query.execute(operation, request_parameters)
                reply = format_result(command.kind, result)
        except (UniversalQueryParseError, UniversalQueryError, CrewRosterError) as exc:
            reply = str(exc)
        except Exception:
            reply = "万能查询服务暂时不可用，发送“菜单”查看所有功能。"
        return self._deliver_replies(message, (reply,), route)

    def _route(self, match: KeywordMatch | None) -> str:
        if match and match.kind == "summary":
            return "summary"
        if match and self.entertainment.has_route(match.kind):
            return match.kind
        return "ai"

    def _conversation_name(self, conversation: ConversationKey) -> str:
        return self.conversation_names.get(conversation.value) or conversation.conversation_id

    def _message_for_ai(self, message: CanonicalMessage) -> CanonicalMessage:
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

    def _mirror_inbound(self, message: CanonicalMessage) -> None:
        target = self.mirror_conversation
        if target is None or target == message.conversation:
            return
        try:
            sender = message.actor.display_name.strip() or message.actor.actor_id or "未知联系人"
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
            self._publish(
                "message_mirrored",
                message=message,
                conversation=target,
                text=text,
                data={
                    "source_conversation": message.conversation.value,
                    "target_conversation": target.value,
                    "chunk_count": len(delivery_ids),
                },
            )
            if self.sender:
                results = self.delivery.flush(self.sender, conversation=target)
                for result in results:
                    self._publish_delivery(target, result)
        except Exception as exc:
            self._publish(
                "message_mirror_failed",
                message=message,
                conversation=target,
                state="failed",
                detail=str(exc),
                data={
                    "source_conversation": message.conversation.value,
                    "target_conversation": target.value,
                },
            )

    def _deliver_replies(
        self,
        message: CanonicalMessage,
        replies: Iterable[object],
        route: str,
        *,
        turn_id: str = "",
        cancel_event=None,
        reply_position_start: int = 1,
    ) -> HandleResult:
        delivered_replies: list[str] = []
        all_delivery_ids: list[str] = []
        delivery_failed = False
        for generated in replies:
            if cancel_event is not None and cancel_event.is_set():
                return self._finish_cancelled(message, route, turn_id=turn_id)
            reply = str(getattr(generated, "text", generated) or "").strip()
            if not reply:
                continue
            position = int(
                getattr(generated, "position", reply_position_start + len(delivered_replies))
                or reply_position_start
            )
            total = int(getattr(generated, "total", 1) or 1)
            delivered_reply, delivery_ids, failed = self._deliver_one_reply(
                message,
                reply,
                route,
                turn_id=turn_id,
                position=position,
                total=total,
            )
            delivered_replies.append(delivered_reply)
            all_delivery_ids.extend(delivery_ids)
            delivery_failed = delivery_failed or failed
        if delivery_failed:
            return HandleResult(
                "delivery_failed",
                route,
                replies=tuple(delivered_replies),
                delivery_ids=tuple(all_delivery_ids),
                error="发送结果已记录",
            )
        self.delivery.mark_inbound(message.message_id, "completed", message.conversation)
        return HandleResult("completed", route, replies=tuple(delivered_replies), delivery_ids=tuple(all_delivery_ids))

    def _deliver_one_reply(
        self,
        message: CanonicalMessage,
        reply: str,
        route: str,
        *,
        turn_id: str,
        position: int,
        total: int,
    ) -> tuple[str, tuple[str, ...], bool]:
        delivered_reply = self._format_reply(reply, route)
        source_message_id = f"{message.message_id}:reply:{position}"
        delivery_ids = tuple(
            self.delivery.enqueue_text(
                message.conversation,
                delivered_reply,
                source_message_id=source_message_id,
                max_chars=self.config.max_reply_chars,
            )
        )
        self.delivery.mark_inbound(message.message_id, "queued", message.conversation)
        data = {
            "chunk_count": len(delivery_ids),
            "delivery_ids": list(delivery_ids),
            "reply": delivered_reply,
            "reply_position": position,
            "reply_total": total,
        }
        self._publish("reply_queued", message=message, route=route, text=delivered_reply, turn_id=turn_id, data=data)
        self._publish("reply_generated", message=message, route=route, text=delivered_reply, turn_id=turn_id, data=data)
        failed = False
        if self.sender:
            results = self.delivery.flush(self.sender, conversation=message.conversation)
            for result in results:
                self._publish_delivery(message.conversation, result)
            current_results = [result for result in results if result.delivery_id in delivery_ids]
            failed = any(result.status == "failed" for result in current_results)
        return delivered_reply, delivery_ids, failed

    def _format_reply(self, reply: str, route: str) -> str:
        """Apply presentation-only prefixes at the final delivery boundary."""
        if route != "ai":
            return reply
        prefix = self.config.runtime.ai_reply_prefix.strip()
        return f"{prefix}\n{reply}" if prefix else reply

    def _deliver_progress_notice(
        self,
        conversation: ConversationKey,
        message_id: str,
        text: str,
        *,
        notice_key: str,
    ) -> None:
        notice = str(text or "").strip()
        if not notice:
            return
        try:
            self.delivery.enqueue_text(
                conversation,
                notice,
                source_message_id=f"{message_id}:progress:{notice_key}",
                max_chars=self.config.max_reply_chars,
            )
            if self.sender:
                results = self.delivery.flush(self.sender, conversation=conversation)
                for result in results:
                    self._publish_delivery(conversation, result)
        except Exception as exc:
            self._publish(
                "progress_notice_failed",
                conversation=conversation,
                state="failed",
                detail=str(exc),
                data={"notice": notice_key},
            )

    def _deliver_skill_loading_notice(self, event: RuntimeEvent) -> None:
        template = self.config.runtime.skill_loading_notice.strip()
        if not template or event.conversation is None or not event.message_id:
            return
        try:
            arguments = json.loads(str(event.data.get("arguments") or "{}"))
        except (TypeError, ValueError):
            return
        if not isinstance(arguments, dict):
            return
        skill_name = str(arguments.get("name") or "").strip()
        display_name = str(self.config.runtime.skill_display_names.get(skill_name) or "").strip()
        if not display_name:
            return
        self._deliver_progress_notice(
            event.conversation,
            event.message_id,
            template.replace("{skill}", display_name),
            notice_key=f"skill:{skill_name}",
        )

    def publish(self, event: RuntimeEvent) -> None:
        try:
            self.events.publish(event)
        except Exception:
            pass
        if event.kind == "tool_started" and event.tool_name == "skill_load":
            self._deliver_skill_loading_notice(event)

    def _finish_ignored(self, message: CanonicalMessage, reason: str) -> HandleResult:
        self.delivery.mark_inbound(message.message_id, "ignored", message.conversation)
        self._publish("message_ignored", message=message, state="ignored", detail=reason, data={"reason": reason})
        return HandleResult("ignored", "ignore", reason)

    def _finish_cancelled(self, message: CanonicalMessage, route: str, *, turn_id: str = "") -> HandleResult:
        self.delivery.mark_inbound(message.message_id, "cancelled", message.conversation)
        self._publish("processing_cancelled", message=message, route=route, state="cancelled", detail="stop_requested", turn_id=turn_id)
        return HandleResult("cancelled", route, reason="stop_requested")

    def _finish_failed(self, message: CanonicalMessage, route: str, exc: Exception, *, turn_id: str = "") -> HandleResult:
        self.delivery.mark_inbound(message.message_id, "failed", message.conversation)
        self._publish("processing_failed", message=message, route=route, state="failed", detail=str(exc), turn_id=turn_id)
        return HandleResult("failed", route, error=str(exc))

    def _publish(
        self,
        kind: str,
        *,
        message: CanonicalMessage | None = None,
        conversation: ConversationKey | None = None,
        route: str = "",
        tool_name: str = "",
        tool_call_id: str = "",
        state: str = "",
        ok: bool | None = None,
        text: str = "",
        detail: str = "",
        data: Mapping[str, object] | None = None,
        turn_id: str = "",
    ) -> None:
        event = RuntimeEvent(
            kind,
            conversation=conversation or (message.conversation if message else None),
            message_id=message.message_id if message else "",
            turn_id=turn_id,
            route=route,
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            state=state,
            ok=ok,
            text=text,
            detail=detail,
            data=dict(data or {}),
        )
        self.publish(event)

    def _publish_delivery(self, conversation: ConversationKey | None, result) -> None:
        status = str(getattr(result, "status", "unknown"))
        self._publish(
            "delivery_settled",
            conversation=conversation,
            state=status,
            ok=status == "sent",
            detail=str(getattr(result, "error", "") or ""),
            data={
                "delivery_id": str(getattr(result, "delivery_id", "") or ""),
                "remote_message_id": str(getattr(result, "remote_message_id", "") or ""),
                "error": str(getattr(result, "error", "") or ""),
                "attempts": int(getattr(result, "attempts", 0) or 0),
            },
        )

    def _command_reply(self, command: str, message: CanonicalMessage) -> str:
        if command == "help":
            entertainment_help = "；".join(
                line.removeprefix("关键词：")
                for line in self.entertainment.help_lines
            )
            return (
            "欢迎使用EHOMEBOT！\n\n"
            "基础功能：\n"
            "查看BOT所有功能：菜单\n"
            "查看运行状态：状态\n"
            "停止当前回复：停止\n"
            "清空上下文：清空\n"
            "\n"
            "万能查询：\n"
            "查 飞行经历 姓名 YYYY/MM/DD-YYYY/MM/DD\n"
            "查 背景 姓名\n"
            "查 资质 资格代码\n"
            "查 CAAC 注册人员\n"
            "锁班（查看可用类型）\n"
            "锁班 姓名 锁班类型 YYYY/MM/DD-YYYY/MM/DD [备注内容]\n"
            "\n"
            "历史功能：\n"
            "总结 X天\n"
            "总结 全部\n"
            "龙王统计\n"
            "潜水统计\n"
            "\n"
            "娱乐功能：\n"
            f"关键词：{entertainment_help}；"
            )
        return (
            "EhomeBot 运行中\n"
            f"会话：{message.conversation.value}\n"
            f"模型服务：{'可用' if self.ai_available else '不可用'}\n"
            f"正在生成：{'是' if self.turns.active(message.conversation) else '否'}\n"
            f"待发送：{len(self.delivery.pending())}"
        )

    def flush(self):
        results = self.delivery.flush(self.sender) if self.sender else []
        for result in results:
            self._publish_delivery(getattr(result, "conversation", None), result)
        return results


def _message_type(value: object) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _with_service_menu_hint(message: str) -> str:
    text = str(message or "").strip()
    marker = "服务暂时不可用"
    if marker not in text:
        return text
    service = text.split(marker, 1)[0].strip()
    return f"{service}{marker}，发送“菜单”查看所有功能。"


def _universal_operation(kind: str, parameters: Mapping[str, object]) -> tuple[str, dict[str, object]]:
    if kind == "flight_stats":
        return "flight-stats.query", dict(parameters)
    if kind == "background":
        return "personnel-info.basic", dict(parameters)
    if kind == "qualification":
        return "qualification-roster.native-export", {
            "fleetCdToArray": ["777"],
            "activeStatusArray": ["ZAIZHI", "WAIBU", "TUIXIU", "LIZHI"],
            "operQualArray": str(parameters["operQualArray"]),
        }
    if kind == "caac_count":
        return "caac-pilot-export.pilot-list", {"page": 1, "rows": 1}
    raise UniversalQueryError("不支持的万能查询类型。")


def _find_lock_option(options: Iterable[Mapping[str, object]], label: str) -> Mapping[str, object] | None:
    target = str(label or "").strip()
    for option in options:
        names = {
            str(option.get("label") or "").strip(),
            str(option.get("displayLabel") or "").strip(),
            str(option.get("value") or "").strip(),
        }
        if target in names:
            return option
    return None
