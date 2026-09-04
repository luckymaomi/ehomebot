"""EhomeBot 唯一启动入口。"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ai.agent.service import AIService  # noqa: E402
from ai.providers.fake import FakeAIProvider  # noqa: E402
from app.application import build_application  # noqa: E402
from app.lifecycle import LifecycleState  # noqa: E402
from app.config.loader import load_config  # noqa: E402
from app.presentation import render_banner  # noqa: E402
from channels.fake import CallbackInboundSource, CallbackOutboundSender  # noqa: E402
from channels.inbound.eim import EimInboundSource  # noqa: E402
from core.contracts import ConversationKey, InboundMessage  # noqa: E402
from history.feature import HistoryFeature, HistoryFilter  # noqa: E402
from history.providers import NdjsonHistoryProvider  # noqa: E402
from history.summary import MessageSummaryService  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="EhomeBot 消息编排运行时")
    parser.add_argument("command", nargs="?", choices=["history"], help="机器人子功能")
    parser.add_argument("history_action", nargs="?", choices=["search", "summary", "export"], help="历史子功能操作")
    parser.add_argument("--check", action="store_true", help="检查配置和运行时组合")
    parser.add_argument("--config", type=Path, default=None, help="JSON 配置文件")
    parser.add_argument("--demo", action="store_true", help="使用 fake 渠道运行本地演示")
    parser.add_argument("--input", type=Path, help="历史 NDJSON 根目录")
    parser.add_argument("--output", type=Path, help="历史导出文件")
    parser.add_argument("--conversation-type", choices=["personal", "group"], default="personal")
    parser.add_argument("--conversation-id", default="")
    parser.add_argument("--sender-id", default="")
    parser.add_argument("--sender-name", default="")
    parser.add_argument("--start", default="")
    parser.add_argument("--end", default="")
    parser.add_argument("--days", type=int, default=3)
    parser.add_argument("--limit", type=int, default=1000)
    return parser


def check() -> int:
    try:
        config = load_config()
        if config.context_limit < 1 or config.max_reply_chars < 100:
            raise ValueError("上下文或回复长度配置无效")
        application = build_application(config)
        application.close()
    except Exception as exc:
        print(f"EhomeBot check failed: {exc}")
        return 1
    print("EhomeBot check passed.")
    return 0


def run_demo(config_path: Path | None) -> int:
    config = load_config(config_path)
    inbound = CallbackInboundSource()
    sender = CallbackOutboundSender()
    ai = AIService(config.models, {config.active_model: FakeAIProvider("演示回复")})
    application = build_application(config, inbound_source=inbound, sender=sender, ai=ai)
    try:
        application.start()
        key = ConversationKey("personal", "demo")
        result = application.runtime.handle(InboundMessage(f"demo-{uuid.uuid4().hex}", key, "demo-user", text="/help"))
        print(result.as_dict())
        print(f"已生成投递：{len(sender.requests)} 条")
    finally:
        application.close()
    return 0


def run(config_path: Path | None) -> int:
    config = load_config(config_path)
    print(render_banner())
    print(f"版本：{config.version} | 模型：{config.active_model}")
    script = os.getenv("EHOMEBOT_INBOUND_SCRIPT", "")
    source = EimInboundSource(script, bot_id=config.bot_id) if script else None
    application = build_application(config, inbound_source=source)
    try:
        application.start()
        print(f"运行状态：{application.lifecycle.state.value}")
        if source is None:
            print("等待 E 家客户端登录；设置 EHOMEBOT_INBOUND_SCRIPT 后启用实时入站。")
            return 0
        while application.lifecycle.state in {LifecycleState.ONLINE, LifecycleState.WAITING_FOR_EIM}:
            time.sleep(1)
    except KeyboardInterrupt:
        print("收到停止信号。")
    finally:
        application.close()
    return 0


def _boundary(value: str, *, end: bool = False):
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    if end and len(value) == 10:
        parsed += timedelta(days=1)
    return parsed


def history_command(args) -> int:
    if args.input is None or not args.input.is_dir():
        print("历史子功能需要 --input 指向 NDJSON 根目录", file=sys.stderr)
        return 2
    provider = NdjsonHistoryProvider(args.input)
    config = load_config(args.config)
    ai = AIService(config.models)
    summary = MessageSummaryService(provider, ai, default_days=config.runtime.summary_days_default, max_messages=config.runtime.summary_max_messages)
    feature = HistoryFeature(provider, summary)
    conversation = ConversationKey(args.conversation_type, args.conversation_id) if args.conversation_id else None
    criteria = HistoryFilter(conversation, args.sender_id, args.sender_name, _boundary(args.start), _boundary(args.end, end=True))
    action = args.history_action or "search"
    if action == "search":
        values = feature.query(criteria, limit=args.limit)
        print(json.dumps({"items": [
            {"conversation_type": item.conversation.conversation_type, "conversation_id": item.conversation.conversation_id, "message_id": item.message_id, "sender_id": item.sender_id, "sender_name": item.sender_name, "sent_at": item.sent_at.isoformat(), "message_type": item.message_type, "text": item.text}
            for item in values
        ]}, ensure_ascii=False))
        return 0
    if action == "summary":
        if conversation is None:
            print("summary 需要 --conversation-id", file=sys.stderr)
            return 2
        print(feature.summarize(criteria, days=args.days))
        return 0
    if args.output is None:
        print("export 需要 --output", file=sys.stderr)
        return 2
    count = feature.export(criteria, args.output, limit=args.limit)
    print(json.dumps({"status": "completed", "output": str(args.output), "messages": count}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.check:
        return check()
    if args.demo:
        return run_demo(args.config)
    if args.command == "history":
        return history_command(args)
    return run(args.config)


if __name__ == "__main__":
    raise SystemExit(main())
