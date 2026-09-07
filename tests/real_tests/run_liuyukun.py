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
from dataclasses import dataclass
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
from channels.eim.session import EimSession
from channels.eim.stream import EimMessageSource
from channels.outbound.correlation import OutboundCorrelation
from channels.outbound.sender import EimOutboundSender
from core.contracts import Actor, CanonicalMessage, ConversationKey
from history.authentication import CloudAuthenticationStore
from history.eim.directory import ConversationDirectory
from history.eim.provider import EimCloudHistoryProvider
from observability.logger import EventLogger
from observability.events import RuntimeEventHub


TARGET = "刘玉琨"
OUTPUT = ROOT / "research-output" / "real-liuyukun"


class RuntimeRecorder:
    def __init__(self):
        self._condition = threading.Condition()
        self.completions = []
        self.received = []
        self.events = []
        self.timings: list[dict[str, object]] = []
        self._observed_at: dict[str, float] = {}
        self._processing_started: dict[str, float] = {}
        self._phase_started: dict[tuple[str, str], float] = {}
        self._phase_timings: list[dict[str, object]] = []

    def publish(self, event) -> None:
        now = time.perf_counter()
        with self._condition:
            self.events.append(event)
            if event.kind == "channel_message_observed" and event.message_id:
                self._observed_at[event.message_id] = now
            elif event.kind == "message_received":
                self.received.append(event)
            elif event.kind == "processing_started" and event.message_id:
                self._processing_started[event.message_id] = now
            elif event.kind == "message_completed" and event.message_id:
                self.completions.append(event)
                started = self._processing_started.pop(event.message_id, self._observed_at.get(event.message_id, now))
                self.timings.append({
                    "message_id": event.message_id,
                    "status": event.state,
                    "route": event.route,
                    "elapsed_seconds": now - started,
                })
            if event.turn_id and event.kind in {"model_wait_started", "tool_started"}:
                self._phase_started[(event.turn_id, event.kind)] = now
            finished_kind = {"model_wait_finished": "model_wait_started", "tool_finished": "tool_started", "tool_failed": "tool_started"}.get(event.kind)
            if event.turn_id and finished_kind:
                started = self._phase_started.pop((event.turn_id, finished_kind), None)
                if started is not None:
                    self._phase_timings.append({
                        "phase": "model_wait" if finished_kind == "model_wait_started" else "tool",
                        "tool": event.tool_name,
                        "ok": event.ok,
                        "elapsed_seconds": now - started,
                    })
            self._condition.notify_all()

    def metrics(self, ack_receipts: list[dict[str, object]]) -> dict[str, object]:
        return {
            "runtime_messages": _duration_summary([float(item["elapsed_seconds"]) for item in self.timings]),
            "observed_to_handler": _duration_summary([
                float(item["observed_to_handler_seconds"])
                for item in self.timings
                if "observed_to_handler_seconds" in item
            ]),
            "model_wait": _duration_summary([
                float(item["elapsed_seconds"])
                for item in self._phase_timings
                if item["phase"] == "model_wait"
            ]),
            "tool": _duration_summary([
                float(item["elapsed_seconds"])
                for item in self._phase_timings
                if item["phase"] == "tool"
            ]),
            "native_ack": _duration_summary([
                float(item["elapsed_seconds"])
                for item in ack_receipts
            ]),
            "commands": self.timings,
            "phases": self._phase_timings,
        }

    def wait_for_completion(self, message_id: str, *, timeout: float):
        deadline = time.monotonic() + timeout
        with self._condition:
            while True:
                for event in self.completions:
                    if event.message_id == message_id:
                        return CompletionResult.from_event(event)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"等待 Runtime 完成事件超时：{message_id}")
                self._condition.wait(min(remaining, 1.0))

    def elapsed_for(self, message_id: str) -> float:
        for item in reversed(self.timings):
            if item["message_id"] == message_id:
                return float(item["elapsed_seconds"])
        return 0.0


@dataclass(frozen=True)
class CompletionResult:
    status: str
    route: str
    reason: str
    error: str
    delivery_ids: tuple[str, ...]

    @classmethod
    def from_event(cls, event) -> "CompletionResult":
        data = event.data
        return cls(
            str(event.state),
            str(event.route),
            str(data.get("reason") or ""),
            str(data.get("error") or ""),
            tuple(str(value) for value in data.get("delivery_ids", ())),
        )


def resolve_account(account_root: Path | None = None):
    identity, references, employees, member_names = ConversationDirectory(account_root).load_context()
    matches = [item for item in references if item.conversation_type == "personal" and item.conversation_title == TARGET]
    if len(matches) != 1:
        raise RuntimeError(f"授权目标 {TARGET} 必须唯一匹配，当前为 {len(matches)} 条")
    target = ConversationKey("personal", str(matches[0].conversation_id))
    return identity, references, employees, member_names, target


def inject_operator_message(session: EimSession, conversation: ConversationKey, text: str, label: str) -> dict[str, object]:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    evidence_path = OUTPUT / f"{stamp}-{label}.json"
    receipt = session.send(conversation, text)
    evidence = {
        "label": label,
        "message_id": receipt.message_id,
        "builder_count": receipt.builder_count,
        "ack_count": receipt.ack_count,
        "ack_result": receipt.ack_result,
        "elapsed_seconds": receipt.elapsed_seconds,
        "attach_count": session.attach_count,
        "load_count": session.load_count,
        "evidence": str(evidence_path),
    }
    evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    return evidence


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


def _duration_summary(values: list[float]) -> dict[str, object]:
    if not values:
        return {"count": 0, "min_seconds": None, "avg_seconds": None, "p50_seconds": None, "p95_seconds": None, "max_seconds": None}
    ordered = sorted(values)
    def percentile(fraction: float) -> float:
        index = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * fraction))))
        return ordered[index]
    return {
        "count": len(ordered),
        "min_seconds": ordered[0],
        "avg_seconds": sum(ordered) / len(ordered),
        "p50_seconds": percentile(0.50),
        "p95_seconds": percentile(0.95),
        "max_seconds": ordered[-1],
    }


def run(argv: list[str] | None = None) -> dict[str, object]:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account-root", type=Path, help="E 家账号数据根目录")
    parser.add_argument("--home", type=Path, default=Path(".ehomebot"), help="EhomeBot 本地数据目录")
    parser.add_argument(
        "--database-path",
        type=Path,
        help="真实验收使用的 Runtime SQLite；省略时创建隔离临时库，不触碰账号主库",
    )
    parser.add_argument("--command-timeout", type=float, default=360.0, help="每条命令最长等待秒数")
    parser.add_argument("--skip-all-history", action="store_true", help="跳过全量历史压力验证")
    args = parser.parse_args(argv)

    client = active_client()
    identity, references, employees, member_names, conversation = resolve_account(args.account_root)
    config = load_config(home=args.home, account_id=identity.workspace_id)
    if config.active_model != "siliconflow":
        raise RuntimeError(f"真实验收必须使用 siliconflow，当前为 {config.active_model}")
    if not config.models.get(config.active_model).api_key:
        raise RuntimeError("真实验收需要 models.toml 中 siliconflow 的真实 API Key")
    temporary_database = None
    database_path = args.database_path
    if database_path is None:
        temporary_database = tempfile.TemporaryDirectory()
        database_path = Path(temporary_database.name) / "runtime.sqlite3"
    database_path.parent.mkdir(parents=True, exist_ok=True)
    config = replace(config, runtime=replace(config.runtime, database_path=database_path))

    presenter = ConsolePresenter(references, member_names)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    event_log = OUTPUT / f"runtime-{datetime.now().strftime('%Y%m%d-%H%M%S')}.ndjson"
    logger = EventLogger(event_log)
    recorder = RuntimeRecorder()
    event_sink = RuntimeEventHub((logger, presenter, recorder))
    correlation = OutboundCorrelation()
    channel_session = EimSession(
        client.pid,
        account_root=args.account_root,
        protocol_user_id=identity.protocol_user_id,
    )
    source = EimMessageSource(
        channel_session,
        bot_name=identity.display_name,
        protocol_user_id=identity.protocol_user_id,
        correlation=correlation,
        event_sink=event_sink,
    )
    sender = EimOutboundSender(channel_session, correlation=correlation)
    authentication_path = args.home / "accounts" / identity.workspace_id / "cloud-authentication.json"
    authentication = CloudAuthenticationStore(authentication_path, identity.workspace_id).load()
    if authentication is None:
        raise RuntimeError(f"缺少历史认证文件：{authentication_path}")
    history = EimCloudHistoryProvider(identity, references, employees, member_names, authentication)
    application = build_application(
        config,
        inbound_source=source,
        channel_session=channel_session,
        sender=sender,
        history=history,
        event_sink=event_sink,
    )
    results: list[dict[str, object]] = []
    ack_receipts: list[dict[str, object]] = []
    commands = [
        ("help", "/help"),
        ("plain", "EhomeBot 真实验收普通消息"),
        ("love-diary", "舔狗日记"),
        ("countdown-day", "倒数日"),
        ("kfc-thursday", "疯狂星期四"),
        ("summary-3d", "总结 3天"),
        ("summary-30d", "总结 30天"),
        ("summary-100d", "总结 100天"),
    ]
    if not args.skip_all_history:
        commands.append(("summary-all", "总结 全部"))

    try:
        application.start(activate=False)
        wait_until_ready(source)
        if not application.activate():
            raise RuntimeError("E 家消息会话已就绪但 Runtime 激活失败")
        for label, text in commands:
            injection = inject_operator_message(channel_session, conversation, text, label)
            ack_receipts.append(injection)
            message = CanonicalMessage(
                str(injection["message_id"]),
                conversation,
                Actor(identity.protocol_user_id, identity.display_name),
                "outbound",
                "operator",
                text=text,
            )
            result = recorder.wait_for_completion(message.message_id, timeout=args.command_timeout)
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
                "runtime_elapsed_seconds": recorder.elapsed_for(message.message_id),
            })

        for label, text in (
            ("status", "/status"),
            ("clear", "/clear"),
            ("stop-idle", "/stop"),
        ):
            injection = inject_operator_message(channel_session, conversation, text, label)
            ack_receipts.append(injection)
            message = CanonicalMessage(
                str(injection["message_id"]),
                conversation,
                Actor(identity.protocol_user_id, identity.display_name),
                "outbound",
                "operator",
                text=text,
            )
            result = recorder.wait_for_completion(message.message_id, timeout=args.command_timeout)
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
                "runtime_elapsed_seconds": recorder.elapsed_for(message.message_id),
            })

        tool_events = [item for item in recorder.events if item.kind in {"tool_finished", "tool_failed"}]
        if not any(item.tool_name == "history_query" for item in tool_events):
            raise RuntimeError("未观察到 history_query 工具调用")
        expected_operator_texts = {text for _label, text in commands}
        expected_operator_texts.update({"/status", "/clear", "/stop"})
        unexpected_operator = [
            event
            for event in recorder.received
            if event.data.get("origin") == "operator" and event.text.strip() not in expected_operator_texts
        ]
        if unexpected_operator:
            raise RuntimeError(f"观察到 {len(unexpected_operator)} 条自动消息被误识别为本人消息")
        responding = _client_responding(client.pid)
        if not responding:
            raise RuntimeError("真实验收结束后 E 家客户端未正常响应")
        return {
            "target": TARGET,
            "account_name": identity.display_name,
            "workspace_id": identity.workspace_id,
            "protocol_user_id": identity.protocol_user_id,
            "active_model": config.active_model,
            "send": True,
            "commands": results,
            "history_tool_calls": sum(
                item.tool_name == "history_query" for item in tool_events
            ),
            "unexpected_operator_messages": 0,
            "client_responding": responding,
            "attach_count": channel_session.attach_count,
            "load_count": channel_session.load_count,
            "event_log": str(event_log),
            "metrics": recorder.metrics(ack_receipts),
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
