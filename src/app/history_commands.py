from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

from ai.agent.service import AIService
from ai.prompt.builder import PromptBuilder
from app.config.loader import load_config
from core.contracts import ConversationKey
from history.feature import HistoryFeature, HistoryFilter
from history.providers import NdjsonHistoryProvider
from history.summary import MessageSummaryService
from history.eim.cli import main as run_eim_history


LOCAL_ACTIONS = {"search", "summary", "select"}


def run_history_command(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help"}:
        _print_help()
        return 0
    if argv[0] not in LOCAL_ACTIONS:
        return run_eim_history(argv)
    args = _build_local_parser().parse_args(argv)
    if not args.input.is_dir():
        print("历史子功能需要 --input 指向 NDJSON 根目录", file=sys.stderr)
        return 2
    provider = NdjsonHistoryProvider(args.input)
    config = load_config(args.settings, home=args.home)
    ai = AIService(config.models)
    summary = MessageSummaryService(
        provider,
        ai,
        default_days=config.runtime.summary_days_default,
        max_messages=config.runtime.summary_max_messages,
        prompts=PromptBuilder(config.models.prompt),
    )
    feature = HistoryFeature(provider, summary)
    conversation = ConversationKey(args.conversation_type, args.conversation_id) if args.conversation_id else None
    criteria = HistoryFilter(
        conversation,
        args.sender_id,
        args.sender_name,
        _boundary(args.start),
        _boundary(args.end, end=True),
    )
    action = args.action
    if action == "search":
        values = feature.query(criteria, limit=args.limit)
        print(json.dumps({"items": [_message_dict(item) for item in values]}, ensure_ascii=False))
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


def _build_local_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="main.py history", description="查询、总结或筛选已有 E 家历史")
    parser.add_argument("action", choices=sorted(LOCAL_ACTIONS))
    parser.add_argument("--input", type=Path, required=True, help="历史 NDJSON 根目录")
    parser.add_argument("--output", type=Path, help="select 输出文件")
    parser.add_argument("--settings", type=Path, default=None, help="EhomeBot 设置文件")
    parser.add_argument("--home", type=Path, default=Path(".ehomebot"), help="EhomeBot 本地数据目录")
    parser.add_argument("--conversation-type", choices=["personal", "group"], default="personal")
    parser.add_argument("--conversation-id", default="")
    parser.add_argument("--sender-id", default="")
    parser.add_argument("--sender-name", default="")
    parser.add_argument("--start", default="")
    parser.add_argument("--end", default="")
    parser.add_argument("--days", type=_summary_days, default=3, help="总结天数或 all")
    parser.add_argument("--limit", type=int, default=1000)
    return parser


def _summary_days(value: str) -> int | None:
    normalized = str(value).strip().lower()
    if normalized in {"all", "全部", "所有"}:
        return None
    days = int(normalized)
    if not 1 <= days <= 180:
        raise ValueError("总结时间范围为 1 到 180 天")
    return days


def _print_help() -> None:
    print(
        "EhomeBot 历史子功能\n"
        "  history export   从当前 E 家导出云端历史\n"
        "  history search   查询已有 NDJSON 历史\n"
        "  history summary  总结已有 NDJSON 历史\n"
        "  history select   筛选并导出已有 NDJSON 历史\n"
        "  history sessions/messages/stats/derive/validate  检索与派生能力"
    )


def _boundary(value: str, *, end: bool = False):
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    if end and len(value) == 10:
        parsed += timedelta(days=1)
    return parsed


def _message_dict(item) -> dict[str, str]:
    return {
        "conversation_type": item.conversation.conversation_type,
        "conversation_id": item.conversation.conversation_id,
        "message_id": item.message_id,
        "sender_id": item.sender_id,
        "sender_name": item.sender_name,
        "sent_at": item.sent_at.isoformat(),
        "message_type": item.message_type,
        "text": item.text,
    }
