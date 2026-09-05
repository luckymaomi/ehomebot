from __future__ import annotations

from app.config.allowlist import export_conversations


def export_account_allowlist(workspace, conversations) -> tuple[int, int]:
    _path, personal_count, group_count = export_conversations(workspace.allowlist_path, conversations)
    return personal_count, group_count
