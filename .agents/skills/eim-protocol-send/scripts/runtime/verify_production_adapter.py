"""Verify the resident EimSession adapter against its authorized test targets."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "channels").is_dir())
sys.path.insert(0, str(ROOT / "src"))

from channels.eim.client import active_client  # noqa: E402
from channels.eim.send import NativeMessageFactory  # noqa: E402
from channels.eim.session import EimSession  # noqa: E402
from core.contracts import ConversationKey  # noqa: E402
from history.eim.snapshot import discover_account_root  # noqa: E402


TARGETS = (
    ("personal", "1117366", "刘俊霖"),
    ("group", "1760923351010913961", "杂多"),
)
CONTENT = "EhomeBot 8.17.010 生产适配验证，请忽略。"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="只检查客户端适配器和固定测试会话，不发送消息",
    )
    args = parser.parse_args(argv)
    client = active_client()
    account_root = discover_account_root()
    factory = NativeMessageFactory(account_root=account_root)
    for conversation_type, conversation_id, expected_name in TARGETS:
        route = factory.route_loader(ConversationKey(conversation_type, conversation_id))
        if route.target_name != expected_name:
            raise RuntimeError(
                f"测试会话不匹配：{conversation_type}:{conversation_id} "
                f"解析为 {route.target_name!r}，预期 {expected_name!r}"
            )

    if args.check:
        print(json.dumps({
            "status": "ok",
            "client_version": client.version,
            "client_sha256": client.file_sha256,
            "targets": [
                {"type": kind, "id": conversation_id, "name": name}
                for kind, conversation_id, name in TARGETS
            ],
        }, ensure_ascii=False, separators=(",", ":")))
        return 0

    session = EimSession(
        client.pid,
        client_version=client.version,
        client_sha256=client.file_sha256,
        account_root=account_root,
        protocol_user_id="1091396",
        message_factory=factory,
        dispatch_timeout=45,
        ack_timeout=30,
    )
    session.start()
    try:
        ready_deadline = time.monotonic() + 30
        while time.monotonic() < ready_deadline and not session.ready() and session.online():
            time.sleep(0.25)
        if not session.ready():
            raise RuntimeError(session.stop_reason or "等待 EimSession 就绪超时")

        for conversation_type, conversation_id, expected_name in TARGETS:
            receipt = session.send(
                ConversationKey(conversation_type, conversation_id),
                CONTENT,
            )
            result = {
                "status": "ok",
                "client_version": client.version,
                "client_sha256": client.file_sha256,
                "target": {
                    "type": conversation_type,
                    "id": conversation_id,
                    "name": expected_name,
                },
                "message_id": receipt.message_id,
                "builder_count": receipt.builder_count,
                "ack_count": receipt.ack_count,
                "ack_result": receipt.ack_result,
            }
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
            if receipt.builder_count != 1 or receipt.ack_count != 1 or receipt.ack_result != 0:
                raise RuntimeError(f"目标 {expected_name} 未取得唯一成功 ACK")
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
