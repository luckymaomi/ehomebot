from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Mapping

from core.contracts import RuntimeEvent
from app.presentation.tool_projection import tool_call_detail, tool_failure_detail, tool_label, tool_result_detail
from features.registry import ENTERTAINMENT_KEYWORDS, ENTERTAINMENT_LABELS


class ConsolePresenter:
    """Projects channel and Runtime events to the local terminal."""

    def __init__(
        self,
        conversations: Iterable[object] = (),
        member_names: Mapping[str, Mapping[str, str]] | None = None,
        *,
        output: Callable[[str], None] = print,
    ):
        self.output = output
        self.titles = {
            str(getattr(item, "conversation_id", "")): str(getattr(item, "conversation_title", ""))
            for item in conversations
        }
        self.member_names = member_names or {}
        self._lock = threading.Lock()

    def account_bound(self, account_name: str, account_id: str, workspace) -> None:
        self._write(f"机器人账号：{account_name or '未命名账号'}（{account_id}）")
        self._write(f"账号数据：{workspace.root}")

    def allowlist_summary(self, policy) -> None:
        personal = self._enabled_names(getattr(policy, "personal_allowlist", ()))
        groups = self._enabled_names(getattr(policy, "group_allowlist", ()))
        self._write(f"[启动检查] 当前可用白名单 | 私聊：{personal} | 群聊：{groups}")

    def runtime_connecting(self) -> None:
        self._write("[机器人启动] 正在连接南航 E 家消息流")

    def runtime_online(self, model: str) -> None:
        self._write(f"[机器人启动] 已就绪 | 当前模型：{model}")

    def startup_checked(self, ai_available: bool) -> None:
        if ai_available:
            self._write("[机器人启动] 启动检查完成，所有功能均正常，可以开始使用。")
        else:
            self._write("[机器人启动] 启动检查完成，AI 功能暂不可用，其他功能均正常，可以开始使用。")

    def _write_channel_status(self, payload: Mapping[str, object]) -> None:
        event = payload.get("event")
        if event == "session_ready":
            self._write("[消息会话] 收发通道已就绪")
        elif event == "session_stopped":
            self._write(f"[消息会话] 已停止：{payload.get('reason', '')}")
        elif event == "frida_error":
            self._write(f"[消息会话] 原生脚本失败：{payload.get('detail', '未知错误')}")
        elif event == "missing_export":
            self._write(f"[实时监听] 当前客户端缺少协议入口：{payload.get('function', '')}")
        elif event == "diagnostic":
            self._write(f"[实时监听] {payload.get('error', '协议诊断事件')}")

    def publish(self, event: RuntimeEvent) -> None:
        """Project the canonical RuntimeEvent stream into terminal text."""
        conversation = self._event_conversation(event)
        if event.kind == "channel_status":
            self._write_channel_status(event.data)
        elif event.kind == "channel_message_observed" and event.data.get("origin") == "automation":
            self._write(f"[自动发送] {conversation}：{event.text}")
        elif event.kind == "message_received":
            self._write_message_event(event)
        elif event.kind == "processing_started":
            labels = {"reply": "AI 回复", "summary": "消息总结", **ENTERTAINMENT_LABELS}
            self._write(f"[正在处理] {conversation} | {labels.get(event.route, '回复')}")
        elif event.kind == "model_wait_started":
            self._write(f"[模型] {conversation} | 正在思考中")
        elif event.kind == "model_wait_finished":
            elapsed = self._elapsed_suffix(event.data.get("elapsed_seconds"))
            if event.ok is False:
                self._write(f"[模型] {conversation} | 请求失败：{event.detail}{elapsed}")
            else:
                self._write(f"[模型] {conversation} | 已返回{elapsed}")
        elif event.kind == "tool_started":
            detail = tool_call_detail(event.tool_name, str(event.data.get("arguments") or ""))
            suffix = f" | {detail}" if detail else ""
            self._write(f"[工具调用] {conversation} | {tool_label(event.tool_name)}{suffix}")
        elif event.kind == "history_page_read":
            self._write(self._history_page_line(conversation, event.data))
        elif event.kind == "tool_finished":
            history = event.data.get("history")
            detail = self._history_result_detail(history) if event.tool_name == "history_query" else ""
            detail = detail or tool_result_detail(event.tool_name, str(event.data.get("output") or ""))
            self._write(f"[工具完成] {conversation} | {tool_label(event.tool_name)} | {detail}")
        elif event.kind == "tool_failed":
            self._write(f"[工具失败] {conversation} | {tool_label(event.tool_name)} | {tool_failure_detail(event.tool_name)}")
        elif event.kind == "reply_generated":
            self._write(f"[生成回复] {conversation}：{event.text}")
        elif event.kind == "delivery_settled":
            self._write_delivery(event)
        elif event.kind == "turn_stop_requested":
            state = "已请求停止" if event.data.get("stopped") else "当前没有正在生成的回复"
            self._write(f"[停止回复] {conversation} | {state}")
        elif event.kind == "processing_cancelled":
            self._write(f"[已停止] {conversation} | 未生成投递")
        elif event.kind in {"processing_failed", "content_source_failed"}:
            self._write(f"[处理失败] {conversation} | {event.detail}")
        elif event.kind == "message_ignored" and event.data.get("reason") == "personal_question_required":
            self._write(f"[未触发] {conversation} | 私聊 AI 请以“问 内容”发送")
        elif event.kind == "message_ignored" and event.data.get("reason") == "operator_non_command":
            self._write(f"[未触发] {conversation} | 本人普通消息不触发机器人")
        elif event.kind == "message_completed" and event.state in {"failed", "delivery_failed"}:
            self._write(f"[处理完成] {conversation} | 状态：{event.state}{('：' + event.detail) if event.detail else ''}")
        elif event.kind == "message_mirrored":
            name = self._conversation_name(event.conversation.conversation_id if event.conversation else "")
            self._write(f"[消息同步] 已投递到{name}：{event.text}")

    def lifecycle_stopped(self, reason: str) -> None:
        self._write(f"[机器人停止] {reason}")

    def _event_conversation(self, event: RuntimeEvent) -> str:
        return self._conversation_name(event.conversation.conversation_id if event.conversation else "")

    def _write_message_event(self, event: RuntimeEvent) -> None:
        data = event.data
        conversation = event.conversation
        if conversation is None:
            return
        scope = "群聊" if conversation.conversation_type == "group" else "私聊"
        name = self._conversation_name(conversation.conversation_id)
        origin = str(data.get("origin") or "")
        sender_id = str(data.get("sender_id") or "")
        sender_name = str(data.get("sender_name") or "")
        sender = sender_name or self.member_names.get(conversation.conversation_id, {}).get(sender_id) or sender_id or "未知联系人"
        if origin == "remote":
            mention = " @机器人" if data.get("mentioned_bot") else ""
            self._write(f"[收到消息] {scope} {name} | {sender}{mention}：{event.text}")
        elif origin == "operator":
            text = event.text.strip()
            label = "本人命令" if text.startswith("/") or text in ENTERTAINMENT_KEYWORDS else "本人消息"
            self._write(f"[{label}] {scope} {name}：{event.text}")
        else:
            self._write(f"[自动发送] {scope} {name}：{event.text}")

    def _write_delivery(self, event: RuntimeEvent) -> None:
        if event.state == "sent":
            message_id = str(event.data.get("remote_message_id") or "")
            suffix = f" | 消息ID：{message_id}" if message_id else ""
            self._write(f"[发送成功] ACK result:0{suffix}")
        elif event.state == "retrying":
            self._write(f"[发送重试] {event.detail}")
        else:
            self._write(f"[发送失败] {event.detail}")

    def _conversation_name(self, conversation_id: str) -> str:
        return self.titles.get(str(conversation_id)) or str(conversation_id) or "未知会话"

    @staticmethod
    def _elapsed_suffix(value: object) -> str:
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            return ""
        return f" | 耗时：{seconds:.1f}秒" if seconds >= 0 else ""

    @staticmethod
    def _history_page_line(conversation: str, data: Mapping[str, object]) -> str:
        page = int(data.get("page") or 0)
        page_records = int(data.get("page_records") or 0)
        collected = int(data.get("collected_records") or 0)
        earliest = str(data.get("earliest") or "无")
        latest = str(data.get("latest") or "无")
        return f"[历史查询] {conversation} | 第 {page} 页 | 本页 {page_records} 条 | 累计 {collected} 条 | {earliest} 至 {latest}"

    @staticmethod
    def _history_result_detail(value: object) -> str:
        if not isinstance(value, Mapping):
            return ""
        records = int(value.get("records") or 0)
        earliest = str(value.get("earliest") or "无")
        latest = str(value.get("latest") or "无")
        status = "服务端已结束" if value.get("server_end") is True else "服务端范围已完成"
        missing = int(value.get("missing_details") or 0)
        suffix = f" | 缺失详情：{missing} 条" if missing else ""
        return f"{records} 条 | {earliest} 至 {latest} | {status}{suffix}"

    @staticmethod
    def _enabled_names(entries: Iterable[object]) -> str:
        values = []
        for entry in entries:
            if not bool(getattr(entry, "enabled", False)):
                continue
            name = str(getattr(entry, "name", "")).strip()
            identifier = str(getattr(entry, "id", "")).strip()
            values.append(name or identifier)
        return " ".join(values) or "无"

    def _write(self, text: str) -> None:
        with self._lock:
            self.output(text)
