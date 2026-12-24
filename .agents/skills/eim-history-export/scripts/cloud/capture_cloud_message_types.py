"""采集云端文本、语音、图片、视频和撤回详情，并保留完整私有正文证据。"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from channels.eim.client import active_client, supports_client_version  # noqa: E402
from history.authentication import CloudAuthenticationStore  # noqa: E402
from history.eim.directory import ConversationDirectory  # noqa: E402
from history.eim.protocol import CloudClient, decode_message_text  # noqa: E402


RESEARCH_OUTPUT = (ROOT / "research-output").resolve()
EXPECTED_TYPES = {0: 2, 1: 1, 2: 1, 4: 1, 50: 1}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--conversation-id", help="目标会话稳定 ID")
    target.add_argument("--conversation-title", help="目标会话精确名称")
    parser.add_argument("--output-dir", type=Path, help="必须位于 research-output 下的新目录")
    parser.add_argument("--rebuild-existing", type=Path, help="从 research-output 下既有采集目录重建完整私有汇总")
    parser.add_argument("--poll-seconds", type=float, default=2.0, help="云端轮询间隔")
    parser.add_argument("--timeout-seconds", type=float, default=600.0, help="最长采集时间")
    parser.add_argument("--page-size", type=int, default=50, help="每次读取的最新云端索引数")
    parser.add_argument("--check", action="store_true", help="只检查脚本、依赖和采集状态机")
    return parser.parse_args(argv)


def compact_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def validate_output(path: Path) -> Path:
    resolved = path.resolve()
    if resolved == RESEARCH_OUTPUT or RESEARCH_OUTPUT not in resolved.parents:
        raise ValueError("采集目录必须是 research-output 的子目录")
    if resolved.exists():
        raise FileExistsError(f"采集目录已存在：{resolved}")
    return resolved


def validate_existing_output(path: Path) -> Path:
    resolved = path.resolve()
    if resolved == RESEARCH_OUTPUT or RESEARCH_OUTPUT not in resolved.parents:
        raise ValueError("既有采集目录必须是 research-output 的子目录")
    if not resolved.is_dir():
        raise FileNotFoundError(f"既有采集目录不存在：{resolved}")
    return resolved


def select_conversation(conversations, conversation_id: str = "", conversation_title: str = ""):
    identifier = str(conversation_id or "").strip()
    title = str(conversation_title or "").strip()
    if not identifier and not title:
        value = input("请输入目标会话的精确名称或稳定 ID：").strip()
        matches = [
            item for item in conversations
            if item.conversation_title == value or str(item.conversation_id) == value
        ]
    elif identifier:
        matches = [item for item in conversations if str(item.conversation_id) == identifier]
    else:
        matches = [item for item in conversations if item.conversation_title == title]
    if len(matches) != 1:
        raise LookupError(f"目标会话必须唯一精确匹配，当前匹配 {len(matches)} 个")
    return matches[0]


def index_payload(session, current_user_id: int, page_size: int) -> dict[str, object]:
    is_group = session.conversation_type == "group"
    other_user_id = int(session.conversation_id) if not is_group and str(session.conversation_id).isdigit() else 0
    return {
        "groupId": str(session.conversation_id) if is_group else "0",
        "roleId": int(session.role_id),
        "roleType": int(session.role_type),
        "sessionTime": 0,
        "sessionType": 1 if is_group else 0,
        "size": page_size,
        "userId": current_user_id,
        "userIdMax": max(current_user_id, other_user_id) if not is_group else 0,
        "userIdMin": min(current_user_id, other_user_id) if not is_group else 0,
    }


def detail_payload(session, current_user_id: int, indexes: list[dict[str, object]]) -> dict[str, object]:
    return {
        "dwDstUserId": current_user_id,
        "msgParams": [
            {"msgId": str(item["msgId"]), "msgTime": int(item["msgTime"])}
            for item in indexes
        ],
        "receiverRoleId": int(session.role_id),
        "receiverRoleType": int(session.role_type),
    }


def fetch_latest(client: CloudClient, session, current_user_id: int, page_size: int) -> tuple[dict, list[dict]]:
    page = client.post("queryMsgSession", index_payload(session, current_user_id, page_size))
    if not isinstance(page, dict) or not isinstance(page.get("msgDetails"), list):
        raise RuntimeError("queryMsgSession 未返回有效索引对象")
    indexes = []
    seen = set()
    for item in page["msgDetails"]:
        if not isinstance(item, dict):
            continue
        message_id = str(item.get("msgId") or "")
        if not message_id or message_id in seen or item.get("msgTime") is None:
            continue
        seen.add(message_id)
        indexes.append({"msgId": message_id, "msgTime": int(item["msgTime"])})
    details = []
    for offset in range(0, len(indexes), 20):
        result = client.post(
            "queryRoamingDetail",
            detail_payload(session, current_user_id, indexes[offset:offset + 20]),
        )
        if not isinstance(result, list):
            raise RuntimeError("queryRoamingDetail 未返回详情数组")
        details.extend(item for item in result if isinstance(item, dict))
    return page, details


def record_fingerprint(detail: dict) -> str:
    observed = {
        "message_id": str(detail.get("dwMsgId") or ""),
        "message_type": detail.get("cmsgType"),
        "source_message_id": str(detail.get("dwSrcMsgId") or ""),
        "content": detail.get("aszMsgContent"),
        "message_length": detail.get("dwMsgLen"),
    }
    return hashlib.sha256(compact_json(observed).encode("utf-8")).hexdigest()


def decode_content(detail: dict) -> tuple[bytes, str | None]:
    try:
        raw = base64.b64decode(str(detail.get("aszMsgContent") or ""), validate=True)
    except (ValueError, TypeError):
        return b"", None
    candidates = [raw]
    if raw.startswith(bytes(10)):
        candidates.insert(0, raw[10:].rstrip(b"\0"))
    for value in candidates:
        try:
            return raw, value.decode("utf-8")
        except UnicodeDecodeError:
            continue
    return raw, None


def private_record(detail: dict, payload_dir: Path) -> dict[str, object]:
    result = dict(detail)
    message_id = str(detail.get("dwMsgId") or "unknown")
    fingerprint = record_fingerprint(detail)[:12]
    raw, text = decode_content(detail)
    if raw:
        payload = payload_dir / f"{message_id}-{fingerprint}.bin"
        payload.write_bytes(raw)
        result["decoded_payload_file"] = payload.name
        result["decoded_payload_sha256"] = hashlib.sha256(raw).hexdigest()
        result["decoded_payload_bytes"] = len(raw)
    if text is not None:
        result["decoded_payload_utf8"] = text
    return result


def private_summary_record(detail: dict, source_record: dict | None = None) -> dict[str, object]:
    raw, text = decode_content(detail)
    result = dict(detail)
    result["decoded_payload_bytes"] = len(raw)
    result["decoded_payload_sha256"] = hashlib.sha256(raw).hexdigest() if raw else ""
    if text is not None:
        result["decoded_payload_utf8"] = text
    result["normalized_nine_field_text"] = decode_message_text(detail, source_record)
    return result


def load_private_records(path: Path) -> list[dict]:
    records = []
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"私有详情第 {line_number} 行不是有效 JSON") from exc
            if not isinstance(value, dict):
                raise ValueError(f"私有详情第 {line_number} 行不是对象")
            records.append(value)
    return records


def recall_verifications(client, session, current_user_id: int, records: list[dict]) -> list[dict]:
    records_by_id = {str(item.get("dwMsgId") or ""): item for item in records}
    result = []
    for recall in records:
        try:
            is_recall = int(recall.get("cmsgType")) == 50
        except (TypeError, ValueError):
            is_recall = False
        if not is_recall:
            continue
        source_message_id = str(recall.get("dwSrcMsgId") or "")
        source = records_by_id.get(source_message_id)
        verification = {
            "recall_message_id": str(recall.get("dwMsgId") or ""),
            "source_message_id": source_message_id,
            "source_present_in_capture": source is not None,
            "query_after_recall_succeeded": False,
            "source_after_recall": None,
        }
        if source is None or not source_message_id or source_message_id == "0":
            result.append(verification)
            continue
        details = client.post(
            "queryRoamingDetail",
            detail_payload(session, current_user_id, [{
                "msgId": source_message_id,
                "msgTime": int(source.get("dwSendTime") or 0),
            }]),
        )
        if isinstance(details, list):
            returned = next(
                (
                    item for item in details
                    if isinstance(item, dict) and str(item.get("dwMsgId") or "") == source_message_id
                ),
                None,
            )
            if returned is not None:
                verification["query_after_recall_succeeded"] = True
                verification["source_after_recall"] = private_summary_record(returned)
        result.append(verification)
    return result


def write_private_summary(
    *,
    output: Path,
    eim,
    identity,
    session,
    client,
    baseline_count: int | None,
    records: list[dict],
    snapshots: list[dict],
    interrupted: bool,
) -> dict:
    counts = captured_types(records)
    records_by_id = {str(item.get("dwMsgId") or ""): item for item in records}
    recall_records = [item for item in records if str(item.get("cmsgType")) == "50"]
    recall_source_ids = {
        str(item.get("dwSrcMsgId") or "") for item in recall_records
        if str(item.get("dwSrcMsgId") or "") not in {"", "0"}
    }
    verifications = recall_verifications(
        client,
        session,
        int(identity.protocol_user_id),
        records,
    )
    summary = {
        "status": "completed" if requirements_met(records) else "incomplete",
        "stopped_by_user": interrupted,
        "cloud_is_authority": True,
        "local_database_role": "routing_only",
        "client_version": eim.version,
        "conversation_type": session.conversation_type,
        "conversation_id": session.conversation_id,
        "conversation_title": session.conversation_title,
        "baseline_count": baseline_count,
        "captured_records": len(records),
        "captured_types": dict(sorted(counts.items())),
        "requirements": dict(EXPECTED_TYPES),
        "records": [
            private_summary_record(
                item,
                records_by_id.get(str(item.get("dwSrcMsgId") or "")),
            )
            for item in records
        ],
        "recall": {
            "records": len(recall_records),
            "source_message_id_present": bool(recall_source_ids),
            "source_id_matches_observed_message": any(value in records_by_id for value in recall_source_ids),
            "source_query_after_recall_succeeded": any(
                item["query_after_recall_succeeded"] for item in verifications
            ),
            "verifications": verifications,
        },
        "snapshots": snapshots,
        "private_details": "cloud-details-private.ndjson",
        "payload_directory": "payloads",
    }
    summary_path = output / "summary-private.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def captured_types(details: list[dict]) -> Counter:
    return Counter(int(item.get("cmsgType")) for item in details if str(item.get("cmsgType", "")).isdigit())


def requirements_met(details: list[dict]) -> bool:
    counts = captured_types(details)
    return all(counts[message_type] >= count for message_type, count in EXPECTED_TYPES.items())


def self_check() -> int:
    synthetic = [
        {"dwMsgId": "1", "cmsgType": 0},
        {"dwMsgId": "2", "cmsgType": 2},
        {"dwMsgId": "3", "cmsgType": 1},
        {"dwMsgId": "4", "cmsgType": 4},
        {"dwMsgId": "5", "cmsgType": 0},
        {"dwMsgId": "6", "cmsgType": 50, "dwSrcMsgId": "5"},
    ]
    if not requirements_met(synthetic):
        raise RuntimeError("消息类型采集状态机自检失败")
    if validate_output(RESEARCH_OUTPUT / "self-check-target").parent != RESEARCH_OUTPUT:
        raise RuntimeError("输出路径边界自检失败")
    client = active_client()
    if not supports_client_version(client.version, client.file_sha256):
        raise RuntimeError(f"当前 eIM 版本尚未适配：{client.version}")
    print(compact_json({
        "status": "ok",
        "script": str(Path(__file__).resolve()),
        "client_version": client.version,
        "expected_samples": {"text": 2, "voice": 1, "image": 1, "video": 1, "recall": 1},
        "cloud_is_authority": True,
        "local_database_role": "routing_and_optional_cross_check_only",
    }))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.check:
        return self_check()
    if args.poll_seconds < 1:
        raise SystemExit("--poll-seconds 不能小于 1")
    if args.timeout_seconds <= 0:
        raise SystemExit("--timeout-seconds 必须大于 0")
    if not 6 <= args.page_size <= 100:
        raise SystemExit("--page-size 必须在 6 到 100 之间")

    eim = active_client()
    if not supports_client_version(eim.version, eim.file_sha256):
        raise RuntimeError(f"当前 eIM 版本尚未适配：{eim.version}")
    identity, conversations, _employees, _member_names = ConversationDirectory().load_context()
    session = select_conversation(
        conversations,
        str(args.conversation_id or ""),
        str(args.conversation_title or ""),
    )
    auth_path = (
        ROOT / ".ehomebot" / "accounts" / identity.workspace_id
        / "sessions" / eim.session_id / "cloud-authentication.json"
    )
    authentication = CloudAuthenticationStore(auth_path, identity.workspace_id).load()
    if authentication is None:
        raise RuntimeError("当前 eIM 会话尚无云端认证；请先运行 main.py 完成一次启动检查")
    client = CloudClient(authentication)

    if args.rebuild_existing:
        output = validate_existing_output(args.rebuild_existing)
        private_path = output / "cloud-details-private.ndjson"
        records = load_private_records(private_path)
        summary = write_private_summary(
            output=output,
            eim=eim,
            identity=identity,
            session=session,
            client=client,
            baseline_count=None,
            records=records,
            snapshots=[],
            interrupted=True,
        )
        print(
            f"[汇总重建] 状态 {summary['status']}；记录 {len(records)} 条；"
            f"类型 {compact_json(summary['captured_types'])}。",
            flush=True,
        )
        print(
            "[防撤回复查] 撤回后云端原文="
            + ("仍可读取" if summary["recall"]["source_query_after_recall_succeeded"] else "未确认"),
            flush=True,
        )
        print(f"[完整私有汇总] {output / 'summary-private.json'}", flush=True)
        return 0 if summary["status"] == "completed" else 1

    output = validate_output(
        args.output_dir
        or RESEARCH_OUTPUT / f"cloud-message-types-{datetime.now():%Y%m%d-%H%M%S}"
    )
    output.mkdir(parents=True)
    payload_dir = output / "payloads"
    payload_dir.mkdir()
    private_path = output / "cloud-details-private.ndjson"

    baseline_page, baseline_details = fetch_latest(
        client, session, int(identity.protocol_user_id), args.page_size
    )
    baseline_ids = {str(item.get("dwMsgId") or "") for item in baseline_details}
    last_fingerprints = {
        str(item.get("dwMsgId") or ""): record_fingerprint(item)
        for item in baseline_details
    }
    observed: dict[tuple[str, str], dict] = {}
    snapshots = []

    print(f"[云端基线] 已读取 {len(baseline_ids)} 条最新详情。", flush=True)
    print(
        f"[目标会话] {session.conversation_title} | {session.conversation_type} | 已唯一匹配。",
        flush=True,
    )
    print("[采集就绪] 请严格按顺序发送：文本、语音、图片、视频、第二条文本；随后撤回第二条文本。", flush=True)
    print(f"[私有证据] {private_path}", flush=True)

    deadline = time.monotonic() + args.timeout_seconds
    interrupted = False
    with private_path.open("x", encoding="utf-8", newline="\n") as private_stream:
        try:
            while time.monotonic() < deadline:
                page, details = fetch_latest(client, session, int(identity.protocol_user_id), args.page_size)
                current_ids = {str(item.get("dwMsgId") or "") for item in details}
                changed = []
                for detail in details:
                    message_id = str(detail.get("dwMsgId") or "")
                    fingerprint = record_fingerprint(detail)
                    if message_id not in baseline_ids or last_fingerprints.get(message_id) != fingerprint:
                        key = (message_id, fingerprint)
                        if key not in observed:
                            observed[key] = detail
                            changed.append(detail)
                            private_stream.write(compact_json(private_record(detail, payload_dir)) + "\n")
                            private_stream.flush()
                    last_fingerprints[message_id] = fingerprint
                snapshots.append({
                    "captured_at": datetime.now().astimezone().isoformat(),
                    "index_count": len(page.get("msgDetails") or []),
                    "detail_count": len(details),
                    "new_or_changed": len(changed),
                    "baseline_ids_missing": len(baseline_ids - current_ids),
                    "server_end": page.get("end"),
                })
                if changed:
                    counts = captured_types(list(observed.values()))
                    print(
                        "[云端捕获] 新增/变化 " + str(len(changed))
                        + " 条；累计类型 " + compact_json(dict(sorted(counts.items()))),
                        flush=True,
                    )
                if requirements_met(list(observed.values())):
                    break
                time.sleep(args.poll_seconds)
        except KeyboardInterrupt:
            interrupted = True
            print("\n[手工停止] 正在保存已采集的完整私有证据与汇总。", flush=True)

    records = list(observed.values())
    summary = write_private_summary(
        output=output,
        eim=eim,
        identity=identity,
        session=session,
        client=client,
        baseline_count=len(baseline_ids),
        records=records,
        snapshots=snapshots,
        interrupted=interrupted,
    )
    counts = captured_types(records)
    print(
        f"[采集完成] 状态 {summary['status']}；记录 {len(records)} 条；"
        f"类型 {compact_json(dict(sorted(counts.items())))}。",
        flush=True,
    )
    print(
        "[撤回字段] dwSrcMsgId="
        + ("已出现" if summary["recall"]["source_message_id_present"] else "未出现")
        + "；与本次云端消息="
        + ("已匹配" if summary["recall"]["source_id_matches_observed_message"] else "未匹配"),
        flush=True,
    )
    print(f"[完整私有汇总] {output / 'summary-private.json'}", flush=True)
    return 0 if summary["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
