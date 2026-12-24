"""Use local IDs only as locators, then capture quote/combined-forward details from the cloud."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
SRC = ROOT / "src"
DATABASE_SCRIPTS = Path(__file__).resolve().parents[1] / "database"
for import_path in (SRC, DATABASE_SCRIPTS):
    if str(import_path) not in sys.path:
        sys.path.insert(0, str(import_path))

from channels.eim.client import active_client, supports_client_version  # noqa: E402
from eim_sqlite_snapshot import connect_snapshot, discover_account_root  # noqa: E402
from history.authentication import CloudAuthenticationStore  # noqa: E402
from history.eim.directory import ConversationDirectory  # noqa: E402
from history.eim.protocol import CloudClient  # noqa: E402


RESEARCH_OUTPUT = (ROOT / "research-output").resolve()
DEFAULT_TYPES = (61, 64)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--message-type",
        dest="message_types",
        action="append",
        type=int,
        choices=DEFAULT_TYPES,
        help="要取证的本地候选类型，可重复；默认 61 和 64",
    )
    parser.add_argument("--candidate-limit", type=int, default=20, help="每种类型最多尝试的本地候选数")
    parser.add_argument("--samples-per-type", type=int, default=3, help="每种云端类型至少保存的真实样本数")
    parser.add_argument("--output-dir", type=Path, help="必须位于 research-output 下的新目录")
    parser.add_argument("--check", action="store_true", help="只检查脚本、客户端版本和输出边界")
    return parser.parse_args(argv)


def validate_output(path: Path) -> Path:
    resolved = path.resolve()
    if resolved == RESEARCH_OUTPUT or RESEARCH_OUTPUT not in resolved.parents:
        raise ValueError("取证目录必须是 research-output 的子目录")
    if resolved.exists():
        raise FileExistsError(f"取证目录已存在：{resolved}")
    return resolved


def decoded_payload(detail: dict) -> bytes:
    try:
        return base64.b64decode(str(detail.get("aszMsgContent") or ""), validate=True)
    except (TypeError, ValueError):
        return b""


def local_candidates(message_types: tuple[int, ...], limit: int) -> list[dict]:
    account_root = discover_account_root()
    database = connect_snapshot(account_root / "db" / "msg.db")
    placeholders = ",".join("?" for _ in message_types)
    try:
        rows = database.execute(
            "SELECT CAST(msgid_ AS TEXT) AS message_id, CAST(sid_ AS TEXT) AS session_id, "
            "CAST(uid_ AS TEXT) AS user_id, sessionType AS session_type, msgType AS message_type, "
            "msgTime AS message_time, CAST(senderID AS TEXT) AS sender_id, searchText AS search_text, "
            "msgContent AS message_content FROM t_msg_records "
            f"WHERE msgType IN ({placeholders}) ORDER BY msgTime DESC, msgid_ DESC",
            message_types,
        ).fetchall()
    finally:
        database.close()

    counts = {value: 0 for value in message_types}
    result = []
    for row in rows:
        message_type = int(row["message_type"])
        if counts[message_type] >= limit:
            continue
        counts[message_type] += 1
        try:
            content = json.loads(row["message_content"] or "")
        except (TypeError, json.JSONDecodeError):
            content = row["message_content"]
        result.append({
            "message_id": str(row["message_id"]),
            "session_id": str(row["session_id"]),
            "user_id": str(row["user_id"]),
            "session_type": int(row["session_type"]),
            "message_type": message_type,
            "message_time": int(row["message_time"]),
            "sender_id": str(row["sender_id"]),
            "search_text": row["search_text"],
            "message_content": content,
        })
        if all(counts[value] >= limit for value in message_types):
            break
    return result


def detail_payload(session, current_user_id: int, candidate: dict) -> dict[str, object]:
    return {
        "dwDstUserId": current_user_id,
        "msgParams": [{
            "msgId": candidate["message_id"],
            "msgTime": candidate["message_time"],
        }],
        "receiverRoleId": int(session.role_id),
        "receiverRoleType": int(session.role_type),
    }


def self_check() -> int:
    client = active_client()
    if not supports_client_version(client.version, client.file_sha256):
        raise RuntimeError(f"当前 eIM 版本尚未适配：{client.version}")
    target = RESEARCH_OUTPUT / "self-check-structured-cloud"
    if validate_output(target).parent != RESEARCH_OUTPUT:
        raise RuntimeError("输出路径边界自检失败")
    print(json.dumps({
        "status": "ok",
        "client_version": client.version,
        "cloud_is_authority": True,
        "local_database_role": "candidate_locator_only",
        "message_types": list(DEFAULT_TYPES),
    }, ensure_ascii=False, separators=(",", ":")))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.check:
        return self_check()
    if not 1 <= args.candidate_limit <= 100:
        raise SystemExit("--candidate-limit 必须在 1 到 100 之间")
    if not 1 <= args.samples_per_type <= 20:
        raise SystemExit("--samples-per-type 必须在 1 到 20 之间")

    eim = active_client()
    if not supports_client_version(eim.version, eim.file_sha256):
        raise RuntimeError(f"当前 eIM 版本尚未适配：{eim.version}")
    identity, conversations, _employees, _member_names = ConversationDirectory().load_context()
    sessions = {
        (0 if item.conversation_type == "personal" else 1, str(item.conversation_id)): item
        for item in conversations
    }
    auth_path = (
        ROOT / ".ehomebot" / "accounts" / identity.workspace_id
        / "sessions" / eim.session_id / "cloud-authentication.json"
    )
    authentication = CloudAuthenticationStore(auth_path, identity.workspace_id).load()
    if authentication is None:
        raise RuntimeError("当前 eIM 会话尚无云端认证；请先运行 main.py 完成一次启动检查")
    client = CloudClient(authentication)

    message_types = tuple(dict.fromkeys(args.message_types or DEFAULT_TYPES))
    candidates = local_candidates(message_types, args.candidate_limit)
    output = validate_output(
        args.output_dir
        or RESEARCH_OUTPUT / f"cloud-structured-messages-{datetime.now():%Y%m%d-%H%M%S}"
    )
    output.mkdir(parents=True)
    payload_dir = output / "payloads"
    payload_dir.mkdir()
    evidence_path = output / "evidence-private.json"

    evidence = {
        "captured_at": datetime.now().astimezone().isoformat(),
        "client_version": eim.version,
        "cloud_is_authority": True,
        "local_database_role": "candidate_locator_only",
        "requested_types": list(message_types),
        "candidates": [],
    }
    found = Counter()
    for candidate in candidates:
        key = (candidate["session_type"], candidate["session_id"])
        session = sessions.get(key)
        item = {"local_locator": candidate, "conversation": None, "cloud_details": []}
        if session is None:
            item["error"] = "local_session_not_in_current_directory"
            evidence["candidates"].append(item)
            continue
        item["conversation"] = {
            "conversation_type": session.conversation_type,
            "conversation_id": session.conversation_id,
            "conversation_title": session.conversation_title,
            "role_id": session.role_id,
            "role_type": session.role_type,
        }
        details = client.post(
            "queryRoamingDetail",
            detail_payload(session, int(identity.protocol_user_id), candidate),
        )
        if not isinstance(details, list):
            item["error"] = "queryRoamingDetail_not_array"
            evidence["candidates"].append(item)
            continue
        for detail in details:
            if not isinstance(detail, dict):
                continue
            raw = decoded_payload(detail)
            if raw:
                payload_name = f"{detail.get('dwMsgId', 'unknown')}-{hashlib.sha256(raw).hexdigest()[:12]}.bin"
                (payload_dir / payload_name).write_bytes(raw)
                detail = dict(detail)
                detail["decoded_payload_file"] = payload_name
                detail["decoded_payload_bytes"] = len(raw)
                detail["decoded_payload_sha256"] = hashlib.sha256(raw).hexdigest()
            item["cloud_details"].append(detail)
            if str(detail.get("dwMsgId") or "") == candidate["message_id"]:
                found[int(detail.get("cmsgType"))] += 1
        evidence["candidates"].append(item)
        print(
            f"[云端取证] 本地候选 {candidate['message_type']} -> "
            f"云端详情 {len(item['cloud_details'])} 条；已确认类型 {dict(sorted(found.items()))}。",
            flush=True,
        )
        if all(found[value] >= args.samples_per_type for value in message_types):
            break

    evidence["samples_per_type"] = args.samples_per_type
    evidence["confirmed_cloud_types"] = dict(sorted(found.items()))
    evidence["status"] = (
        "completed"
        if all(found[value] >= args.samples_per_type for value in message_types)
        else "incomplete"
    )
    evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[私有证据] {evidence_path}", flush=True)
    print(f"[取证完成] {evidence['status']}；云端类型 {dict(sorted(found.items()))}。", flush=True)
    return 0 if evidence["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
