"""在已授权的刘玉琨私聊上执行 EhomeBot 真实边界验收。"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ai.agent.service import AIService
from ai.prompt.builder import PromptBuilder
from ai.skills.catalog import SkillCatalog
from ai.tools.registry import ToolRegistry
from app.config.loader import load_config
from core.contracts import AIRequest, ConversationKey
from features.phrases import LoveDiaryProvider
from history.eim.directory import ConversationDirectory
from history.eim.provider import EimLocalHistoryProvider
from history.providers import NdjsonHistoryProvider
from history.tool import HistoryQueryTool
from scheduler.service import Scheduler
from ai.skills.catalog import SkillDefinition
from delivery.queue import split_reply


TARGET = "刘玉琨"
SEND_SCRIPT = ROOT / "src" / "channels" / "outbound" / "native" / "protocol.py"
OUTPUT = ROOT / "research-output"


def resolve_target(account_root: Path | None = None) -> ConversationKey:
    _account_name, _account_id, references = ConversationDirectory(account_root).load()
    matches = [item for item in references if item.conversation_type == "personal" and item.conversation_title == TARGET]
    if len(matches) != 1:
        raise RuntimeError(f"授权目标 {TARGET} 必须唯一匹配，当前为 {len(matches)} 条")
    return ConversationKey("personal", str(matches[0].conversation_id))


def send_text(conversation: ConversationKey, text: str, label: str, *, dispatch_timeout: int = 180) -> dict[str, object]:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    chunks = split_reply(text, 500)
    deliveries = []
    for index, chunk in enumerate(chunks):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        suffix = f"-{index + 1:02d}" if len(chunks) > 1 else ""
        content = OUTPUT / f"real-liuyukun-{label}{suffix}-{stamp}.txt"
        result_path = OUTPUT / f"real-liuyukun-{label}{suffix}-{stamp}.json"
        content.write_text(chunk, encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, "-X", "utf8", str(SEND_SCRIPT), "--content-file", str(content),
             "--conversation-type", conversation.conversation_type, "--conversation-id", conversation.conversation_id,
             "--output", str(result_path), "--dispatch-timeout", str(dispatch_timeout), "--ack-timeout", "30"],
            cwd=ROOT, text=True, capture_output=True, encoding="utf-8", errors="replace",
        )
        deliveries.append({"chunk": index + 1, "returncode": completed.returncode, "stdout": completed.stdout.strip(), "stderr": completed.stderr.strip(), "evidence": str(result_path)})
    return {"label": label, "chunks": deliveries, "returncode": 0 if all(item["returncode"] == 0 for item in deliveries) else 1}


def summarize(conversation: ConversationKey, ai: AIService, tools: ToolRegistry, days: int, *, send: bool) -> dict[str, object]:
    request = AIRequest(
        conversation,
        None,
        PromptBuilder().summary_request(days),
        purpose="summary",
        skill_index=SkillCatalog((SkillDefinition("history", "查询当前会话历史并生成消息总结。"),)).index(),
    )
    response = ai.generate(request, tools=tools, tool_defaults={"days": days})
    item = {"label": f"summary-{days}d", "tool_calls": [trace.name for trace in response.tool_trace], "text_length": len(response.text), "status": "generated"}
    if send:
        item["delivery"] = send_text(conversation, response.text, f"summary-{days}d")
    return item


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="历史 NDJSON 根目录，默认使用 research-output")
    parser.add_argument("--account-root", type=Path, help="E 家账号数据根目录")
    parser.add_argument("--send", action="store_true", help="通过 command=61 发送到刘玉琨")
    parser.add_argument("--days", nargs="+", type=int, default=[3, 30, 100])
    args = parser.parse_args(argv)
    conversation = resolve_target(args.account_root)
    config = load_config()
    history = NdjsonHistoryProvider(args.input) if args.input else EimLocalHistoryProvider(args.account_root)
    tools = ToolRegistry((HistoryQueryTool(history, max_messages=config.runtime.summary_max_messages, max_chars=config.context_limit * 2).definition,))
    ai = AIService(config.models, skills=SkillCatalog((SkillDefinition("history", "查询当前会话历史并生成消息总结。"),)))
    results = [summarize(conversation, ai, tools, days, send=args.send) for days in args.days]
    phrase = LoveDiaryProvider().fetch()
    phrase_result = {"label": "phrase-love-diary", "text_length": len(phrase), "status": "generated"}
    if args.send:
        phrase_result["delivery"] = send_text(conversation, phrase, "phrase-love-diary")
    scheduler = Scheduler()
    scheduler.create(conversation, phrase, datetime.now(timezone.utc) - timedelta(seconds=1))
    due = scheduler.run_due(lambda current, text, **_kwargs: send_text(current, text, "scheduled-love-diary") if args.send else {"status": "queued"})
    print(json.dumps({"target": TARGET, "send": args.send, "summaries": results, "phrase": phrase_result, "scheduled_count": len(due)}, ensure_ascii=False, indent=2))
    return 0 if all(item.get("status") == "generated" and (not args.send or item.get("delivery", {}).get("returncode") == 0) for item in results + [phrase_result]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
