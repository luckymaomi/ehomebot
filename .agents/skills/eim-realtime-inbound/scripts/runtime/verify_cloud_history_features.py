"""从 EhomeBot 私有运行日志验收云端群榜和防撤回链路。"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history").is_dir())
RESEARCH_OUTPUT = (ROOT / "research-output").resolve()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, help="指定 .ehomebot/logs 下的账号 NDJSON；默认选择最新文件")
    parser.add_argument("--since", help="只分析该 ISO 8601 时间及之后的事件")
    parser.add_argument("--output-dir", type=Path, help="必须位于 research-output 下的新目录")
    parser.add_argument("--check", action="store_true", help="只用脱敏事件检查分析状态机")
    return parser.parse_args(argv)


def _timestamp(value: object) -> datetime:
    return datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))


def read_events(path: Path, since: datetime | None) -> list[dict[str, object]]:
    records = []
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"日志第 {line_number} 行不是有效 JSON") from exc
            if not isinstance(value, dict):
                raise ValueError(f"日志第 {line_number} 行不是对象")
            if since is not None and _timestamp(value.get("timestamp")) < since:
                continue
            records.append(value)
    return records


def _last(records: list[dict[str, object]], predicate) -> tuple[int, dict[str, object]] | None:
    for index in range(len(records) - 1, -1, -1):
        if predicate(records[index]):
            return index, records[index]
    return None


def _sent_after(records: list[dict[str, object]], index: int, reply: dict[str, object]) -> bool:
    expected = {str(value) for value in reply.get("delivery_ids", ()) if str(value)}
    if not expected:
        return False
    sent = {
        str(item.get("delivery_id") or "")
        for item in records[index + 1:]
        if item.get("event") == "delivery_settled"
        and item.get("conversation") == reply.get("conversation")
        and item.get("state") == "sent"
    }
    return expected <= sent


def analyze(records: list[dict[str, object]]) -> dict[str, object]:
    dragon = _last(records, lambda item: (
        item.get("event") == "reply_generated"
        and item.get("route") == "group_activity"
        and "龙王榜" in str(item.get("text") or "")
    ))
    diving = _last(records, lambda item: (
        item.get("event") == "reply_generated"
        and item.get("route") == "group_activity"
        and "潜水榜" in str(item.get("text") or "")
    ))
    recovered = _last(records, lambda item: (
        item.get("event") == "anti_recall_recovered"
        and item.get("route") == "anti_recall"
    ))
    anti_reply = None
    anti_followup = None
    recall_event = None
    if recovered is not None:
        recovered_index, recovered_record = recovered
        event_message_id = str(recovered_record.get("message_id") or "")
        anti_reply = next((
            (index, item)
            for index, item in enumerate(records[recovered_index + 1:], recovered_index + 1)
            if item.get("event") == "reply_generated"
            and item.get("route") == "anti_recall"
            and str(item.get("message_id") or "") == event_message_id
        ), None)
        if anti_reply is not None:
            anti_followup = next((
                (index, item)
                for index, item in enumerate(records[anti_reply[0] + 1:], anti_reply[0] + 1)
                if item.get("event") == "reply_generated"
                and item.get("route") == "anti_recall_qinghua"
                and str(item.get("message_id") or "") == event_message_id
            ), None)
        recall_event = _last(records[:recovered_index + 1], lambda item: (
            item.get("event") == "message_received"
            and str(item.get("message_id") or "") == event_message_id
            and str(item.get("message_type") or "") == "50"
        ))

    dragon_sent = bool(dragon and _sent_after(records, dragon[0], dragon[1]))
    diving_sent = bool(diving and _sent_after(records, diving[0], diving[1]))
    anti_sent = bool(anti_reply and _sent_after(records, anti_reply[0], anti_reply[1]))
    anti_followup_sent = bool(anti_followup and _sent_after(records, anti_followup[0], anti_followup[1]))
    cloud_recall_id = str(recovered[1].get("cloud_recall_message_id") or "") if recovered else ""
    event_recall_id = str(recovered[1].get("message_id") or "") if recovered else ""
    owner_recall_observed = bool(recall_event and recall_event[1].get("origin") == "operator")
    result = {
        "status": "completed" if dragon_sent and diving_sent and owner_recall_observed and anti_sent and anti_followup_sent else "incomplete",
        "cloud_is_authority": True,
        "local_database_used": False,
        "dragon_report_sent": dragon_sent,
        "diving_report_sent": diving_sent,
        "realtime_recall_type_50_observed": bool(recall_event),
        "owner_recall_operator_observed": owner_recall_observed,
        "anti_recall_notice_sent": anti_sent,
        "anti_recall_qinghua_sent": anti_followup_sent,
        "event_message_id_equals_cloud_recall_message_id": bool(
            event_recall_id and cloud_recall_id and event_recall_id == cloud_recall_id
        ),
        "private_evidence": {
            "dragon_reply": dragon[1] if dragon else None,
            "diving_reply": diving[1] if diving else None,
            "recall_event": recall_event[1] if recall_event else None,
            "recall_recovered": recovered[1] if recovered else None,
            "anti_recall_reply": anti_reply[1] if anti_reply else None,
            "anti_recall_qinghua_reply": anti_followup[1] if anti_followup else None,
        },
    }
    return result


def validate_output(path: Path) -> Path:
    resolved = path.resolve()
    if resolved == RESEARCH_OUTPUT or RESEARCH_OUTPUT not in resolved.parents:
        raise ValueError("输出目录必须是 research-output 的子目录")
    if resolved.exists():
        raise FileExistsError(f"输出目录已存在：{resolved}")
    return resolved


def self_check() -> int:
    conversation = "group:sample"
    records = [
        {"event": "reply_generated", "route": "group_activity", "conversation": conversation, "text": "近7天龙王榜：", "delivery_ids": ["dragon"]},
        {"event": "delivery_settled", "conversation": conversation, "state": "sent", "delivery_id": "dragon"},
        {"event": "reply_generated", "route": "group_activity", "conversation": conversation, "text": "近7天潜水榜：", "delivery_ids": ["diving"]},
        {"event": "delivery_settled", "conversation": conversation, "state": "sent", "delivery_id": "diving"},
        {"event": "message_received", "message_id": "recall", "message_type": 50, "origin": "operator", "conversation": conversation},
        {"event": "anti_recall_recovered", "route": "anti_recall", "message_id": "recall", "cloud_recall_message_id": "recall", "conversation": conversation},
        {"event": "reply_generated", "route": "anti_recall", "message_id": "recall", "conversation": conversation, "text": "检测到 某人 撤回了一条消息，内容为：私有样本。撤回无效，已截图保存", "delivery_ids": ["recall-notice"]},
        {"event": "delivery_settled", "conversation": conversation, "state": "sent", "delivery_id": "recall-notice"},
        {"event": "reply_generated", "route": "anti_recall_qinghua", "message_id": "recall", "conversation": conversation, "text": "测试情话", "delivery_ids": ["recall-qinghua"]},
        {"event": "delivery_settled", "conversation": conversation, "state": "sent", "delivery_id": "recall-qinghua"},
    ]
    result = analyze(records)
    if (
        result["status"] != "completed"
        or not result["owner_recall_operator_observed"]
        or not result["event_message_id_equals_cloud_recall_message_id"]
    ):
        raise RuntimeError("云端历史功能验收状态机自检失败")
    remote_records = [dict(item) for item in records]
    remote_records[4]["origin"] = "remote"
    remote_result = analyze(remote_records)
    if remote_result["status"] != "incomplete" or remote_result["owner_recall_operator_observed"]:
        raise RuntimeError("他人撤回不得冒充本人撤回验收样本")
    if validate_output(RESEARCH_OUTPUT / "self-check-target").parent != RESEARCH_OUTPUT:
        raise RuntimeError("私有输出路径边界自检失败")
    print(json.dumps({"status": "ok", "script": str(Path(__file__).resolve())}, ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.check:
        return self_check()
    since = _timestamp(args.since) if args.since else None
    if args.log:
        log_path = args.log.resolve()
    else:
        candidates = sorted((ROOT / ".ehomebot" / "logs").glob("*.ndjson"), key=lambda item: item.stat().st_mtime)
        if not candidates:
            raise FileNotFoundError(".ehomebot/logs 中没有账号运行日志")
        log_path = candidates[-1].resolve()
    output = validate_output(
        args.output_dir
        or RESEARCH_OUTPUT / f"cloud-history-features-{datetime.now():%Y%m%d-%H%M%S}"
    )
    output.mkdir(parents=True)
    result = analyze(read_events(log_path, since))
    result["source_log"] = str(log_path)
    result["since"] = since.isoformat() if since else None
    result_path = output / "verification-private.json"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        "[验收结果] " + str(result["status"])
        + f" | 龙王榜={result['dragon_report_sent']}"
        + f" | 潜水榜={result['diving_report_sent']}"
        + f" | 实时撤回50={result['realtime_recall_type_50_observed']}"
        + f" | 本人operator撤回={result['owner_recall_operator_observed']}"
        + f" | 防撤回发送={result['anti_recall_notice_sent']}"
        + f" | 防撤回情话发送={result['anti_recall_qinghua_sent']}",
        flush=True,
    )
    print(
        "[ID关系] 实时事件ID与云端撤回ID="
        + ("相等" if result["event_message_id_equals_cloud_recall_message_id"] else "未确认或不相等"),
        flush=True,
    )
    print(f"[私有证据] {result_path}", flush=True)
    return 0 if result["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
