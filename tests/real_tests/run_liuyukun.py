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
from ai.models.catalog import ModelCatalog
from ai.prompt.builder import PromptBuilder
from ai.skills.catalog import SkillCatalog
from ai.tools.registry import ToolRegistry
from app.config.loader import load_config
from core.contracts import AIRequest, ConversationKey
from features.phrases import LoveDiaryProvider
from history.providers import NdjsonHistoryProvider
from history.tool import HistoryQueryTool
from scheduler.service import Scheduler
from ai.skills.catalog import SkillDefinition
from delivery.queue import split_reply


TARGET = "刘玉琨"
CONVERSATION = ConversationKey("personal", "1130830")
SEND_SCRIPT = ROOT / ".agents" / "skills" / "eim-protocol-send" / "scripts" / "runtime" / "send_authorized_message.py"
OUTPUT = ROOT / "research-output"


def send_text(text: str, label: str, *, dispatch_timeout: int = 180) -> dict[str, object]:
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
            [sys.executable, "-X", "utf8", str(SEND_SCRIPT), "--content-file", str(content), "--target", TARGET,
             "--output", str(result_path), "--dispatch-timeout", str(dispatch_timeout), "--ack-timeout", "30"],
            cwd=ROOT, text=True, capture_output=True, encoding="utf-8", errors="replace",
        )
        deliveries.append({"chunk": index + 1, "returncode": completed.returncode, "stdout": completed.stdout.strip(), "stderr": completed.stderr.strip(), "evidence": str(result_path)})
    return {"label": label, "chunks": deliveries, "returncode": 0 if all(item["returncode"] == 0 for item in deliveries) else 1}


def summarize(ai: AIService, tools: ToolRegistry, days: int, *, send: bool) -> dict[str, object]:
    request = AIRequest(
        CONVERSATION,
        None,
        PromptBuilder().summary_request(days),
        purpose="summary",
        skill_index=SkillCatalog((SkillDefinition("history", "查询当前会话历史并生成消息总结。"),)).index(),
    )
    response = ai.generate(request, tools=tools, tool_defaults={"days": days})
    item = {"label": f"summary-{days}d", "tool_calls": [trace.name for trace in response.tool_trace], "text_length": len(response.text), "status": "generated"}
    if send:
        item["delivery"] = send_text(response.text, f"summary-{days}d")
    return item


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="历史 NDJSON 根目录，默认使用 research-output")
    parser.add_argument("--send", action="store_true", help="通过 command=61 发送到刘玉琨")
    parser.add_argument("--days", nargs="+", type=int, default=[3, 30, 100])
    args = parser.parse_args(argv)
    config = load_config()
    history = NdjsonHistoryProvider(args.input or OUTPUT)
    tools = ToolRegistry((HistoryQueryTool(history, max_messages=config.runtime.summary_max_messages, max_chars=config.context_limit * 2).definition,))
    ai = AIService(config.models, skills=SkillCatalog((SkillDefinition("history", "查询当前会话历史并生成消息总结。"),)))
    results = [summarize(ai, tools, days, send=args.send) for days in args.days]
    phrase = LoveDiaryProvider().fetch()
    phrase_result = {"label": "phrase-love-diary", "text_length": len(phrase), "status": "generated"}
    if args.send:
        phrase_result["delivery"] = send_text(phrase, "phrase-love-diary")
    scheduler = Scheduler()
    scheduler.create(CONVERSATION, phrase, datetime.now(timezone.utc) - timedelta(seconds=1))
    due = scheduler.run_due(lambda _conversation, text, **_kwargs: send_text(text, "scheduled-love-diary") if args.send else {"status": "queued"})
    print(json.dumps({"target": TARGET, "conversation": CONVERSATION.value, "send": args.send, "summaries": results, "phrase": phrase_result, "scheduled_count": len(due)}, ensure_ascii=False, indent=2))
    return 0 if all(item.get("status") == "generated" and (not args.send or item.get("delivery", {}).get("returncode") == 0) for item in results + [phrase_result]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
