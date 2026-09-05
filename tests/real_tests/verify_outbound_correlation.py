"""真实验证长文本自动投递与 SENDMSG 回显关联。"""

from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from channels.eim.stream import EimMessageSource
from channels.outbound.correlation import OutboundCorrelation
from channels.outbound.sender import EimOutboundSender
from core.contracts import ConversationKey, ReplyRequest
from history.eim.directory import ConversationDirectory


TARGET = "刘玉琨"


def main() -> int:
    _name, _account, references = ConversationDirectory().load()
    matches = [item for item in references if item.conversation_type == "personal" and item.conversation_title == TARGET]
    if len(matches) != 1:
        print(json.dumps({"status": "failed", "error": f"目标匹配数为 {len(matches)}"}, ensure_ascii=False))
        return 1
    conversation = ConversationKey("personal", str(matches[0].conversation_id))
    text = "EhomeBot 长文本自动投递关联验证：" + "关联状态稳定，自动消息不会触发回复。" * 8
    correlation = OutboundCorrelation()
    observed = []
    condition = threading.Condition()

    def observe(message) -> None:
        with condition:
            observed.append(message)
            condition.notify_all()

    source = EimMessageSource(correlation=correlation, message_observer=observe)
    sender = EimOutboundSender(correlation=correlation)
    source.subscribe(lambda _message: None)
    try:
        deadline = time.monotonic() + 30.0
        while not source.ready() and time.monotonic() < deadline:
            if not source.online():
                raise RuntimeError("E 家实时监听进程已停止")
            time.sleep(0.2)
        if not source.ready():
            raise TimeoutError("等待 E 家实时监听就绪超时")
        delivery_id = f"real-correlation-{uuid.uuid4().hex}"
        result = sender.send(ReplyRequest(delivery_id, conversation, text))
        if result.status != "sent":
            raise RuntimeError(result.error or "长文本未取得发送 ACK")
        with condition:
            deadline = time.monotonic() + 30.0
            while True:
                matched = [message for message in observed if message.text == text]
                if matched:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("监听器未回显长文本")
                condition.wait(min(remaining, 1.0))
        origin = matched[-1].origin
        if origin != "automation":
            raise RuntimeError(f"长文本回显来源错误：{origin}")
        print(json.dumps({
            "status": "passed",
            "target": TARGET,
            "text_length": len(text),
            "origin": origin,
            "ack": "result:0",
        }, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False))
        return 1
    finally:
        source.close()


if __name__ == "__main__":
    raise SystemExit(main())
