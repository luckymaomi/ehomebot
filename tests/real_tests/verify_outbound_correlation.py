"""真实验证两条自动投递共享一个常驻会话并精确关联 ACK。"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
RESEARCH_OUTPUT = (ROOT / "research-output").resolve()
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from channels.eim.client import active_client
from channels.eim.session import EimSession
from channels.eim.stream import EimMessageSource
from channels.outbound.correlation import OutboundCorrelation
from core.contracts import ConversationKey, DeliveryEnvelope
from history.eim.directory import ConversationDirectory


TARGET = "刘玉琨"


def _content_file(value: str) -> Path:
    path = Path(value).resolve()
    if RESEARCH_OUTPUT not in path.parents or not path.is_file():
        raise argparse.ArgumentTypeError("正文文件必须位于 research-output 且已经存在")
    return path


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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--content-file", required=True, type=_content_file)
    parser.add_argument("--account-root", type=Path)
    args = parser.parse_args(argv)
    texts = [line.strip() for line in args.content_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(texts) != 2 or texts[0] == texts[1]:
        parser.error("正文文件必须恰好包含两行不同的非空消息")

    client = active_client()
    _name, account_id, references = ConversationDirectory(args.account_root).load()
    matches = [
        item
        for item in references
        if item.conversation_type == "personal" and item.conversation_title == TARGET
    ]
    if len(matches) != 1:
        print(json.dumps({"status": "failed", "error": f"目标匹配数为 {len(matches)}"}, ensure_ascii=False))
        return 1
    conversation = ConversationKey("personal", str(matches[0].conversation_id))
    correlation = OutboundCorrelation()
    observed = []
    condition = threading.Condition()

    class ObservationSink:
        def publish(self, event) -> None:
            if event.kind != "channel_message_observed":
                return
            observe(event)

    def observe(event) -> None:
        with condition:
            observed.append(event)
            condition.notify_all()

    session = EimSession(
        client.pid,
        account_root=args.account_root,
        protocol_user_id=account_id,
    )
    source = EimMessageSource(
        session,
        protocol_user_id=account_id,
        correlation=correlation,
        event_sink=ObservationSink(),
    )
    source.subscribe(lambda _message: None)
    results = []
    try:
        session.start()
        deadline = time.monotonic() + 60.0
        while not session.ready() and time.monotonic() < deadline:
            if not session.online():
                raise RuntimeError(session.stop_reason or "E 家常驻会话已停止")
            time.sleep(0.05)
        if not session.ready():
            raise TimeoutError("等待 E 家常驻会话就绪超时")

        for index, text in enumerate(texts, start=1):
            request = DeliveryEnvelope(f"resident-real-{uuid.uuid4().hex}", conversation, text)
            correlation.register(request)
            try:
                receipt = session.send(conversation, text)
            except Exception:
                correlation.discard(request)
                raise
            result = {
                "index": index,
                "message_id": receipt.message_id,
                "builder_count": receipt.builder_count,
                "ack_count": receipt.ack_count,
                "ack_result": receipt.ack_result,
                "elapsed_seconds": round(receipt.elapsed_seconds, 3),
                "origin": "pending",
            }
            results.append(result)
            with condition:
                deadline = time.monotonic() + 30.0
                while True:
                    matches = [event for event in observed if event.message_id == receipt.message_id]
                    if matches:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(f"监听器未回显第 {index} 条自动投递")
                    condition.wait(min(remaining, 1.0))
            origin = str(matches[-1].data.get("origin") or "")
            if origin != "automation":
                raise RuntimeError(f"第 {index} 条回显来源错误：{origin}")
            result["origin"] = origin

        if session.attach_count != 1 or session.load_count != 1:
            raise RuntimeError(
                f"常驻会话计数错误：attach={session.attach_count}, load={session.load_count}"
            )
        responding = _client_responding(client.pid)
        if not responding:
            raise RuntimeError("真实验收结束后 E 家客户端未正常响应")
        print(
            json.dumps(
                {
                    "status": "passed",
                    "target": TARGET,
                    "message_count": len(results),
                    "attach_count": session.attach_count,
                    "load_count": session.load_count,
                    "messages": results,
                    "client_responding": responding,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {
                    "status": "failed",
                    "error": str(exc),
                    "attach_count": session.attach_count,
                    "load_count": session.load_count,
                    "messages": results,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 1
    finally:
        source.close()
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
