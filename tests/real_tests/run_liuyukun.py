"""在已授权的“刘玉琨”私聊执行 EhomeBot 完整真实验收。"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from app.application import build_application
from app.config.loader import load_config
from app.presentation.console import ConsolePresenter
from channels.eim.client import active_client
from channels.eim.stream import EimMessageSource
from channels.fake import CallbackOutboundSender
from channels.outbound.correlation import OutboundCorrelation
from channels.outbound.sender import EimOutboundSender
from core.contracts import ConversationKey, MessageEvent
from history.eim.directory import ConversationDirectory
from history.eim.provider import EimLocalHistoryProvider
from history.providers import CompositeHistoryProvider, InMemoryHistoryProvider
from observability.logger import EventLogger


TARGET = "刘玉琨"
SEND_SCRIPT = ROOT / "src" / "channels" / "outbound" / "native" / "protocol.py"
OUTPUT = ROOT / "research-output" / "real-liuyukun"


class RuntimeRecorder:
    def __init__(self, runtime, presenter: ConsolePresenter):
        self.runtime = runtime
        self.presenter = presenter
        self._condition = threading.Condition()
        self.handled: list[tuple[MessageEvent, object]] = []
        self.events: list[dict[str, object]] = []

    def handle(self, message: MessageEvent):
        result = self.runtime.handle(message)
        with self._condition:
            self.handled.append((message, result))
            self._condition.notify_all()
        return result

    def activity(self, event: str, **fields) -> None:
        self.presenter.activity(event, **fields)
        with self._condition:
            self.events.append({"event": event, **fields})
            self._condition.notify_all()

    def wait_for_text(self, text: str, *, start: int, timeout: float):
        deadline = time.monotonic() + timeout
        with self._condition:
            while True:
                for message, result in self.handled[start:]:
                    if message.origin == "operator" and message.text.strip() == text.strip():
                        return message, result
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"等待 Runtime 处理命令超时：{text}")
                self._condition.wait(min(remaining, 1.0))


def resolve_account(account_root: Path | None = None):
    account_name, account_id, references, _employees, member_names = ConversationDirectory(account_root).load_context()
    matches = [item for item in references if item.conversation_type == "personal" and item.conversation_title == TARGET]
    if len(matches) != 1:
        raise RuntimeError(f"授权目标 {TARGET} 必须唯一匹配，当前为 {len(matches)} 条")
    target = ConversationKey("personal", str(matches[0].conversation_id))
    return account_name, str(account_id), references, member_names, target


def inject_operator_message(conversation: ConversationKey, text: str, label: str) -> dict[str, object]:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    content_path = OUTPUT / f"{stamp}-{label}.txt"
    evidence_path = OUTPUT / f"{stamp}-{label}.json"
    content_path.write_text(text, encoding="utf-8")
    completed = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(SEND_SCRIPT),
            "--content-file",
            str(content_path),
            "--conversation-type",
            conversation.conversation_type,
            "--conversation-id",
            conversation.conversation_id,
            "--output",
            str(evidence_path),
            "--dispatch-timeout",
            "180",
            "--ack-timeout",
            "30",
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return {
        "label": label,
        "returncode": completed.returncode,
        "stdout": completed.stdout.strip(),
        "stderr": completed.stderr.strip(),
        "evidence": str(evidence_path),
    }


def synthetic_operator(conversation: ConversationKey, text: str, index: int) -> MessageEvent:
    return MessageEvent(
        f"real-dry-{index}",
        conversation,
        "operator",
        "outbound",
        "operator",
        text=text,
        sent_at=datetime.now(timezone.utc),
    )


def wait_until_ready(source: EimMessageSource, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if source.ready():
            return
        if not source.online():
            raise RuntimeError("E 家实时监听进程已停止")
        time.sleep(0.2)
    raise TimeoutError("等待 E 家实时监听就绪超时")


def require_sent_deliveries(runtime, result, label: str) -> None:
    rows = {item["delivery_id"]: item for item in runtime.delivery.list_deliveries()}
    states = [rows.get(delivery_id, {}).get("status") for delivery_id in result.delivery_ids]
    if any(state != "sent" for state in states):
        raise RuntimeError(f"{label} 的机器人回复未全部发送成功：{states}")


def run(argv: list[str] | None = None) -> dict[str, object]:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account-root", type=Path, help="E 家账号数据根目录")
    parser.add_argument("--home", type=Path, default=Path(".ehomebot"), help="EhomeBot 本地数据目录")
    parser.add_argument("--send", action="store_true", help="真实发送、监听并验证全部消息")
    parser.add_argument("--command-timeout", type=float, default=360.0, help="每条命令最长等待秒数")
    parser.add_argument("--schedule-timeout", type=float, default=120.0, help="定时提醒最长等待秒数")
    parser.add_argument("--skip-all-history", action="store_true", help="跳过全量历史压力验证")
    args = parser.parse_args(argv)

    client = active_client()
    account_name, account_id, references, member_names, conversation = resolve_account(args.account_root)
    config = load_config(home=args.home, account_id=account_id)
    if config.active_model != "siliconflow-deepseek":
        raise RuntimeError(f"真实验收必须使用 siliconflow-deepseek，当前为 {config.active_model}")
    temporary_database = None
    if not args.send:
        temporary_database = tempfile.TemporaryDirectory()
        config = replace(
            config,
            runtime=replace(config.runtime, database_path=Path(temporary_database.name) / "runtime.sqlite3"),
        )

    presenter = ConsolePresenter(references, member_names)
    correlation = OutboundCorrelation()
    source = None
    sender = CallbackOutboundSender()
    if args.send:
        source = EimMessageSource(
            bot_name=account_name,
            correlation=correlation,
            status_handler=presenter.channel_status,
            message_observer=presenter.message,
        )
        sender = EimOutboundSender(correlation=correlation)
    history = CompositeHistoryProvider(EimLocalHistoryProvider(args.account_root), InMemoryHistoryProvider())
    OUTPUT.mkdir(parents=True, exist_ok=True)
    event_log = OUTPUT / f"runtime-{datetime.now().strftime('%Y%m%d-%H%M%S')}.ndjson"
    logger = EventLogger(event_log)
    application = build_application(
        config,
        inbound_source=source,
        sender=sender,
        history=history,
        logger=logger,
    )
    recorder = RuntimeRecorder(application.runtime, presenter)
    application.runtime.activity = recorder.activity
    results: list[dict[str, object]] = []
    commands = [
        ("help", "/ help"),
        ("plain", "EhomeBot 真实验收普通消息"),
        ("phrase", "舔狗日记"),
        ("summary-3d", "/ 总结3天"),
        ("summary-30d", "/ 总结30天"),
        ("summary-100d", "/ 总结100天"),
    ]
    if not args.skip_all_history:
        commands.append(("summary-all", "/ 总结 全部"))
    commands.append(("work-create", "/ work 1分钟后提醒我发送“EhomeBot 定时任务验证成功”"))

    try:
        application.start()
        if source is not None:
            source.handler = recorder.handle
            wait_until_ready(source)
        before_tasks = {task.task_id for task in application.runtime.scheduler.list(conversation, include_completed=True)}
        for index, (label, text) in enumerate(commands):
            start = len(recorder.handled)
            injection = None
            if args.send:
                injection = inject_operator_message(conversation, text, label)
                if injection["returncode"] != 0:
                    raise RuntimeError(f"本人消息发送失败：{label}\n{injection['stderr']}\n{injection['stdout']}")
                message, result = recorder.wait_for_text(text, start=start, timeout=args.command_timeout)
            else:
                message = synthetic_operator(conversation, text, index)
                result = recorder.handle(message)
            expected = "ignored" if label == "plain" else "completed"
            if result.status != expected:
                raise RuntimeError(f"命令 {label} 状态为 {result.status}：{result.error or result.reason}")
            require_sent_deliveries(application.runtime, result, label)
            results.append({
                "label": label,
                "message_id": message.message_id,
                "status": result.status,
                "route": result.route,
                "delivery_ids": list(result.delivery_ids),
                "injection": injection,
            })

        created = [
            task
            for task in application.runtime.scheduler.list(conversation, include_completed=True)
            if task.task_id not in before_tasks
        ]
        if len(created) != 1:
            raise RuntimeError(f"本轮应创建一个日程，实际为 {len(created)} 个")
        scheduled_task = created[0]
        deadline = time.monotonic() + args.schedule_timeout
        scheduled_delivery = None
        while time.monotonic() < deadline:
            application.runtime.run_scheduled()
            triggers = application.runtime.scheduler.repository.list_triggers(scheduled_task.task_id)
            if triggers:
                source_id = triggers[0].delivery_source_id
                matches = [item for item in application.runtime.delivery.list_deliveries() if item["source_message_id"] == source_id]
                if matches and matches[0]["status"] == "sent":
                    scheduled_delivery = matches[0]
                    break
            time.sleep(1.0)
        if scheduled_delivery is None:
            raise TimeoutError("定时提醒未在限定时间内取得发送 ACK")

        for index, (label, text) in enumerate((
            ("status", "/ status"),
            ("clear", "/ clear"),
            ("stop-idle", "/ stop"),
        ), start=len(commands)):
            start = len(recorder.handled)
            injection = None
            if args.send:
                injection = inject_operator_message(conversation, text, label)
                if injection["returncode"] != 0:
                    raise RuntimeError(f"本人消息发送失败：{label}")
                message, result = recorder.wait_for_text(text, start=start, timeout=args.command_timeout)
            else:
                message = synthetic_operator(conversation, text, index)
                result = recorder.handle(message)
            if result.status != "completed":
                raise RuntimeError(f"命令 {label} 状态为 {result.status}：{result.error or result.reason}")
            require_sent_deliveries(application.runtime, result, label)
            results.append({
                "label": label,
                "message_id": message.message_id,
                "status": result.status,
                "route": result.route,
                "delivery_ids": list(result.delivery_ids),
                "injection": injection,
            })

        tool_events = [item for item in recorder.events if item.get("event") == "tool_settled"]
        if not any(getattr(item.get("trace"), "name", "") == "schedule_create" for item in tool_events):
            raise RuntimeError("未观察到 schedule_create 工具调用")
        if not any(getattr(item.get("trace"), "name", "") == "history_query" for item in tool_events):
            raise RuntimeError("未观察到 history_query 工具调用")
        expected_operator_texts = {text for _label, text in commands}
        expected_operator_texts.update({"/ status", "/ clear", "/ stop"})
        unexpected_operator = [
            message
            for message, _result in recorder.handled
            if message.origin == "operator" and message.text.strip() not in expected_operator_texts
        ]
        if unexpected_operator:
            raise RuntimeError(f"观察到 {len(unexpected_operator)} 条自动消息被误识别为本人消息")
        responding = _client_responding(client.pid)
        if args.send and not responding:
            raise RuntimeError("真实验收结束后 E 家客户端未正常响应")
        return {
            "target": TARGET,
            "account_name": account_name,
            "account_id": account_id,
            "active_model": config.active_model,
            "send": args.send,
            "commands": results,
            "history_tool_calls": sum(
                getattr(item.get("trace"), "name", "") == "history_query" for item in tool_events
            ),
            "schedule_tool_calls": sum(
                str(getattr(item.get("trace"), "name", "")).startswith("schedule_") for item in tool_events
            ),
            "scheduled_task_id": scheduled_task.task_id,
            "scheduled_delivery_id": scheduled_delivery["delivery_id"],
            "scheduled_delivery_status": scheduled_delivery["status"],
            "unexpected_operator_messages": 0,
            "client_responding": responding,
            "event_log": str(event_log),
        }
    finally:
        application.close()
        if temporary_database is not None:
            temporary_database.cleanup()


def _client_responding(pid: int) -> bool:
    command = f"$p=Get-Process -Id {int(pid)} -ErrorAction Stop; if($p.Responding){{'true'}}else{{'false'}}"
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        encoding="ascii",
        errors="replace",
        check=False,
    )
    return completed.returncode == 0 and completed.stdout.strip().lower() == "true"


def main(argv: list[str] | None = None) -> int:
    try:
        result = run(argv)
    except Exception as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps({"status": "passed", **result}, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
