from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable


def read_allowlist(path: str | Path) -> dict[str, Any]:
    selected = Path(path)
    if not selected.is_file():
        return {}
    raw = json.loads(selected.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("白名单根节点必须是 JSON 对象")
    return raw


def export_conversations(path: str | Path, conversations: Iterable[Any]) -> tuple[Path, int, int]:
    """Merge the current E家 directory into the human-editable allowlist."""
    selected = Path(path)
    conversations = tuple(conversations)
    raw = read_allowlist(selected)
    result: dict[str, Any] = {
        "说明": raw.get("说明") or {
            "用途": "EhomeBot 会话白名单。只有 enabled 为 true 的会话进入机器人主链路。",
            "身份字段": "id 是 E 家稳定会话 ID；name 和 note 只用于人工识别和备注。",
            "规则": "个人会话收到消息即可回复；群聊必须 @ 当前 E 家账号后回复。",
        },
        "personal": _merge_bucket(raw.get("personal"), conversations, "personal"),
        "groups": _merge_bucket(raw.get("groups"), conversations, "group"),
    }
    selected.parent.mkdir(parents=True, exist_ok=True)
    selected.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return selected, len(result["personal"]), len(result["groups"])


def _merge_bucket(existing: Any, conversations: Iterable[Any], conversation_type: str) -> list[dict[str, Any]]:
    values = existing if isinstance(existing, list) else []
    by_id: dict[str, dict[str, Any]] = {}
    for item in values:
        if isinstance(item, str) and item.strip():
            by_id[item.strip()] = {"id": item.strip(), "name": "", "enabled": True, "note": ""}
        elif isinstance(item, dict) and str(item.get("id", "")).strip():
            item_id = str(item["id"]).strip()
            by_id[item_id] = {
                "id": item_id,
                "name": str(item.get("name", "")),
                "enabled": bool(item.get("enabled", True)),
                "note": str(item.get("note", "")),
            }
    for item in conversations:
        item_type = str(getattr(item, "conversation_type", ""))
        if item_type != conversation_type:
            continue
        item_id = str(getattr(item, "conversation_id", "")).strip()
        if not item_id:
            continue
        current = by_id.get(item_id, {"id": item_id, "name": "", "enabled": False, "note": ""})
        current["name"] = str(getattr(item, "conversation_title", "")) or current["name"]
        by_id[item_id] = current
    return sorted(by_id.values(), key=lambda value: (value["name"], value["id"]))
