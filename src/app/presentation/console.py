from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Mapping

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

    def runtime_connecting(self) -> None:
        self._write("[机器人启动] 正在连接南航 E 家消息流")

    def runtime_online(self, model: str) -> None:
        self._write(f"[机器人启动] 已就绪 | 当前模型：{model}")

    def channel_status(self, payload: dict[str, object]) -> None:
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

    def message(self, message) -> None:
        scope = "群聊" if message.conversation.conversation_type == "group" else "私聊"
        conversation = self._conversation_name(message.conversation.conversation_id)
        sender = self._sender_name(message)
        if message.origin == "remote":
            mention = " @机器人" if message.mentioned_bot else ""
            self._write(f"[收到消息] {scope} {conversation} | {sender}{mention}：{message.text}")
        elif message.origin == "operator":
            text = message.text.strip()
            schedule_command = text == "定时任务" or text.startswith("定时任务 ")
            label = "本人命令" if text.startswith("/") or text in ENTERTAINMENT_KEYWORDS or schedule_command else "本人消息"
            self._write(f"[{label}] {scope} {conversation}：{message.text}")
        else:
            self._write(f"[自动发送] {scope} {conversation}：{message.text}")

    def activity(self, event: str, **fields) -> None:
        message = fields.get("message")
        conversation = self._message_conversation(message)
        if event == "processing_started":
            labels = {"ai": "AI 回复", "summary": "消息总结", "work": "定时任务", **ENTERTAINMENT_LABELS}
            self._write(f"[正在处理] {conversation} | {labels.get(fields.get('route'), '回复')}")
        elif event == "tool_settled":
            trace = fields.get("trace")
            state = "完成" if getattr(trace, "ok", False) else "失败"
            label = "日程工具" if str(getattr(trace, "name", "")).startswith("schedule_") else "历史查询"
            self._write(f"[{label}] {conversation} | {state}")
        elif event == "reply_generated":
            self._write(f"[生成回复] {conversation}：{fields.get('reply', '')}")
        elif event == "delivery_settled":
            result = fields.get("result")
            status = getattr(result, "status", "unknown")
            if status == "sent":
                message_id = getattr(result, "remote_message_id", "")
                suffix = f" | 消息ID：{message_id}" if message_id else ""
                self._write(f"[发送成功] ACK result:0{suffix}")
            elif status == "retrying":
                self._write(f"[发送重试] {getattr(result, 'error', '')}")
            else:
                self._write(f"[发送失败] {getattr(result, 'error', '')}")
        elif event == "turn_stop_requested":
            state = "已请求停止" if fields.get("stopped") else "当前没有正在生成的回复"
            self._write(f"[停止回复] {conversation} | {state}")
        elif event == "processing_cancelled":
            self._write(f"[已停止] {conversation} | 未生成投递")
        elif event == "processing_failed":
            self._write(f"[处理失败] {conversation} | {fields.get('error', '')}")
        elif event == "message_ignored" and fields.get("reason") == "operator_non_command":
            self._write(f"[未触发] {conversation} | 本人普通消息不触发机器人")
        elif event == "scheduled_queued":
            key = fields.get("conversation")
            name = self._conversation_name(getattr(key, "conversation_id", ""))
            self._write(f"[定时任务] {name} | 已加入发送队列")
        elif event == "message_mirrored":
            target = fields.get("target")
            name = self._conversation_name(getattr(target, "conversation_id", ""))
            self._write(f"[消息同步] 已投递到{name}：{fields.get('text', '')}")

    def lifecycle_stopped(self, reason: str) -> None:
        self._write(f"[机器人停止] {reason}")

    def _message_conversation(self, message) -> str:
        if message is None:
            return "当前会话"
        return self._conversation_name(message.conversation.conversation_id)

    def _conversation_name(self, conversation_id: str) -> str:
        return self.titles.get(str(conversation_id)) or str(conversation_id) or "未知会话"

    def _sender_name(self, message) -> str:
        if message.sender_name:
            return message.sender_name
        group = self.member_names.get(message.conversation.conversation_id, {})
        return group.get(message.sender_id) or message.sender_id or "未知联系人"

    def _write(self, text: str) -> None:
        with self._lock:
            self.output(text)
