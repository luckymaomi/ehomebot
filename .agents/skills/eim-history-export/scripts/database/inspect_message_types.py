"""Inspect eIM message component shapes from a read-only SQLite/WAL snapshot."""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
SCRIPT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_ROOT))

from eim_sqlite_snapshot import connect_snapshot, discover_account_root  # noqa: E402


OUTPUT = ROOT / "research-output"
CONTENT_KEYS = {"content", "text", "title", "fileName", "filePath", "url", "senderName", "userName"}
IDENTIFIER_TOKENS = ("id", "token", "md5")


def digest(value: object) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:16]


def scalar_profile(key: str, value: object) -> object:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value if abs(value) < 100000 else {"type": type(value).__name__, "sha256": digest(value)}
    if not isinstance(value, str):
        return {"type": type(value).__name__}
    lowered = key.lower()
    result = {"type": "str", "length": len(value), "sha256": digest(value)}
    if key in CONTENT_KEYS or any(token in lowered for token in IDENTIFIER_TOKENS):
        suffix = Path(value).suffix.lower() if key in {"fileName", "filePath"} else ""
        if suffix:
            result["suffix"] = suffix
        return result
    if key == "msgUIName":
        return value
    if len(value) <= 40 and not any(char in value for char in "\r\n"):
        result["candidate"] = value
    return result


def shape(value: object, key: str = "") -> object:
    if isinstance(value, dict):
        return {str(item_key): shape(item_value, str(item_key)) for item_key, item_value in value.items()}
    if isinstance(value, list):
        return {"type": "list", "length": len(value), "items": [shape(item) for item in value[:5]]}
    if isinstance(value, str) and value[:1] in "[{":
        try:
            nested = json.loads(value)
        except json.JSONDecodeError:
            pass
        else:
            return {"type": "json-string", "value": shape(nested, key)}
    return scalar_profile(key, value)


def component_schema(value: object, prefix: str = "") -> list[tuple[str, str]]:
    result = []
    if isinstance(value, dict):
        for key, nested in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            result.append((path, type(nested).__name__))
            result.extend(component_schema(nested, path))
    elif isinstance(value, list):
        for nested in value:
            result.extend(component_schema(nested, f"{prefix}[]"))
    elif isinstance(value, str) and value[:1] in "[{":
        try:
            nested = json.loads(value)
        except json.JSONDecodeError:
            return result
        result.extend(component_schema(nested, f"{prefix}<json>"))
    return result


def candidate_ids(value: object, prefix: str = "") -> list[tuple[str, str]]:
    result = []
    if isinstance(value, dict):
        for key, nested in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            lowered = str(key).lower()
            if any(token in lowered for token in ("srcmsg", "msgid", "messageid", "parent", "quote", "refer")):
                if isinstance(nested, (str, int)) and str(nested):
                    result.append((path, str(nested)))
            result.extend(candidate_ids(nested, path))
    elif isinstance(value, list):
        for nested in value:
            result.extend(candidate_ids(nested, f"{prefix}[]"))
    elif isinstance(value, str) and value[:1] in "[{":
        try:
            nested = json.loads(value)
        except json.JSONDecodeError:
            return result
        result.extend(candidate_ids(nested, f"{prefix}<json>"))
    return result


def main() -> int:
    account_root = discover_account_root()
    database = connect_snapshot(account_root / "db" / "msg.db")
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    private_path = OUTPUT / f"message-types-private-{timestamp}.json"
    summary_path = OUTPUT / f"message-types-summary-{timestamp}.json"
    try:
        rows = database.execute(
            "SELECT CAST(msgid_ AS TEXT) AS msgid_, CAST(sid_ AS TEXT) AS sid_, "
            "msgType, parentID, foldType, searchText, msgContent FROM t_msg_records "
            "ORDER BY msgType, msgTime, msgid_"
        ).fetchall()
        message_ids = {str(row["msgid_"]) for row in rows}
        ids_by_session = defaultdict(set)
        for row in rows:
            ids_by_session[str(row["sid_"])].add(str(row["msgid_"]))

        counts = Counter()
        parse_errors = Counter()
        components = defaultdict(Counter)
        schemas = defaultdict(Counter)
        parent_matches = defaultdict(Counter)
        candidate_matches = defaultdict(Counter)
        private_rows = defaultdict(list)

        for row in rows:
            message_type = str(row["msgType"])
            counts[message_type] += 1
            parent_id = str(row["parentID"] or "")
            if parent_id and parent_id != "0":
                parent_matches[message_type]["present"] += 1
                parent_matches[message_type]["global_match" if parent_id in message_ids else "global_miss"] += 1
                parent_matches[message_type][
                    "same_session_match" if parent_id in ids_by_session[str(row["sid_"])] else "same_session_miss"
                ] += 1
            try:
                parsed = json.loads(row["msgContent"] or "")
            except (TypeError, json.JSONDecodeError):
                parse_errors[message_type] += 1
                parsed = None
            if isinstance(parsed, list):
                for component in parsed:
                    if isinstance(component, dict):
                        components[message_type][str(component.get("msgUIName") or "<missing>")] += 1
                        schemas[message_type].update(f"{path}:{kind}" for path, kind in component_schema(component))
            candidates = candidate_ids(parsed)
            for path, candidate in candidates:
                key = f"{path}:present"
                candidate_matches[message_type][key] += 1
                candidate_matches[message_type][
                    f"{path}:global_match" if candidate in message_ids else f"{path}:global_miss"
                ] += 1
                candidate_matches[message_type][
                    f"{path}:same_session_match"
                    if candidate in ids_by_session[str(row["sid_"])]
                    else f"{path}:same_session_miss"
                ] += 1
            if len(private_rows[message_type]) < 20:
                private_rows[message_type].append(
                    {
                        "message_id": str(row["msgid_"]),
                        "session_id": str(row["sid_"]),
                        "parent_id": parent_id,
                        "fold_type": row["foldType"],
                        "search_text": row["searchText"],
                        "content": parsed if parsed is not None else row["msgContent"],
                        "shape": shape(parsed),
                    }
                )

        file_schema = [dict(row) for row in database.execute("PRAGMA table_info(t_file_info)")]
        file_counts = [
            dict(row)
            for row in database.execute(
                "SELECT fileType, COUNT(*) AS records, "
                "SUM(CASE WHEN filePath IS NOT NULL AND filePath <> '' THEN 1 ELSE 0 END) AS paths, "
                "SUM(CASE WHEN token IS NOT NULL AND token <> '' THEN 1 ELSE 0 END) AS tokens "
                "FROM t_file_info GROUP BY fileType ORDER BY fileType"
            )
        ]
        join_counts = [
            dict(row)
            for row in database.execute(
                "SELECT m.msgType AS message_type, COUNT(*) AS components, "
                "SUM(CASE WHEN f.fileid_ IS NOT NULL THEN 1 ELSE 0 END) AS file_id_matches, "
                "SUM(CASE WHEN f.msgid_ = m.msgid_ THEN 1 ELSE 0 END) AS message_id_matches "
                "FROM t_msg_records m LEFT JOIN t_file_info f ON f.msgid_ = m.msgid_ "
                "WHERE m.msgType IN (1,2,3,4,7,64) GROUP BY m.msgType ORDER BY m.msgType"
            )
        ]
    finally:
        database.close()

    private_path.write_text(json.dumps(private_rows, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        "status": "ok",
        "account_sha256": digest(account_root.name),
        "message_counts": dict(sorted(counts.items(), key=lambda item: int(item[0]))),
        "json_parse_errors": dict(parse_errors),
        "components": {key: dict(value) for key, value in components.items()},
        "schemas": {key: dict(value) for key, value in schemas.items()},
        "parent_id_matches": {key: dict(value) for key, value in parent_matches.items()},
        "candidate_id_matches": {key: dict(value) for key, value in candidate_matches.items()},
        "file_schema": file_schema,
        "file_counts": file_counts,
        "message_to_file_counts": join_counts,
        "private_evidence": private_path.name,
    }
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": "ok", "summary": str(summary_path), "private": str(private_path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
