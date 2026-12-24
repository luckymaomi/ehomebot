from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from channels.eim.client import SUPPORTED_CLIENT_VERSIONS, detect_client, require_client_session, supports_client_version
from history.authentication import CloudAuthenticationService, CloudAuthenticationStore
from history.eim.directory import ConversationDirectory
from history.eim.errors import AuthenticationExpiredError
from history.eim.models import ConversationRef
from history.eim.provider import EimCloudHistoryProvider
from core.contracts import ConversationKey

from .xlsx import ImportInstruction, WorkbookFormatError, write_conversation_template


def safe_filename(value: str, fallback: str = "未命名会话") -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(value)).strip().rstrip(". ")
    return (name or fallback)[:80].rstrip(". ") or fallback


def format_history_txt_line(record) -> str:
    """与 Agent history_export txt 行格式对齐。"""
    sender = record.sender_name or record.sender_id
    return f"[{record.sent_at.isoformat()}] {sender}: {record.text}\n"


def _atomic_json(path: Path, payload: dict) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class HistoryExportWorkflow:
    def __init__(self, *, account_root: Path | None, home: Path, output_fn: Callable[[str], None] = print):
        self.directory = ConversationDirectory(account_root)
        self.home = Path(home)
        self.output = output_fn

    def check_client(self):
        client = detect_client()
        if not supports_client_version(client.version, client.file_sha256):
            supported = "、".join(SUPPORTED_CLIENT_VERSIONS)
            raise RuntimeError(f"当前版本 {client.version or '未知'} 尚未适配，已验证版本为 {supported}")
        logged_in = require_client_session(client)
        self.output(f"[启动检查] 南航 E 家已登录并在线 | PID：{logged_in.pid}")
        return logged_in

    def prepare(self):
        client = self.check_client()
        identity, conversations, employees, member_names = self.directory.load_context()
        auth_path = self.home / "accounts" / identity.workspace_id / "sessions" / client.session_id / "cloud-authentication.json"
        self._authentication_store = CloudAuthenticationStore(auth_path, identity.workspace_id)
        self.output("[启动检查] 正在读取或捕获当前账号的云端历史凭证。")
        authentication = CloudAuthenticationService(
            self._authentication_store,
        ).acquire().authentication
        self.output("[启动检查] 云端历史凭证已就绪。")
        return identity, conversations, employees, member_names, authentication

    def write_session_template(self, path: Path, conversations: list[ConversationRef]) -> Path:
        result = write_conversation_template(path, conversations)
        self.output(f"[步骤 1] 会话目录 Excel 已生成：{result.resolve()}")
        self.output("请在‘开始日期’和‘结束日期’列填写日期；留空表示导出该会话全部可用历史。")
        return result

    def match(self, instructions: list[ImportInstruction], conversations: list[ConversationRef]):
        by_key = {(item.conversation_type, str(item.conversation_id)): item for item in conversations}
        matched = []
        for instruction in instructions:
            ref = by_key.get((instruction.conversation_type, str(instruction.conversation_id)))
            if ref is None:
                raise WorkbookFormatError(f"会话 ID 不存在：{instruction.conversation_id}")
            matched.append((ref, instruction))
        return matched

    def export(self, *, identity, conversations, employees, member_names, authentication,
               matched, output_root: Path) -> Path:
        output_root = Path(output_root)
        if output_root.exists():
            raise FileExistsError(f"导出目录已存在：{output_root}")
        output_root.mkdir(parents=True)
        provider = EimCloudHistoryProvider(identity, conversations, employees, member_names, authentication)
        refreshed = False
        summaries = []
        for index, (ref, instruction) in enumerate(matched, 1):
            folder = Path("个人" if ref.conversation_type == "personal" else "群聊")
            stem = f"{safe_filename(ref.conversation_title)}__{safe_filename(ref.conversation_id, '无ID')}"
            relative = folder / f"{stem}.ndjson"
            txt_relative = folder / f"{stem}.txt"
            destination = output_root / relative
            txt_destination = output_root / txt_relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            count = pages = missing = 0
            pagination = []
            before_time = 0
            boundary: tuple[str, ...] = ()
            self.output(f"[步骤 3] 导出 {index}/{len(matched)}：{ref.conversation_title} [{ref.conversation_id}]")
            with destination.open("x", encoding="utf-8", newline="\n") as stream, \
                    txt_destination.open("x", encoding="utf-8", newline="\n") as txt_stream:
                while True:
                    try:
                        page = provider.query(
                            ConversationKey(ref.conversation_type, str(ref.conversation_id)),
                            start=instruction.date_range.start_datetime,
                            end=instruction.date_range.end_datetime,
                            limit=100,
                            before_time=before_time,
                            boundary_message_ids=boundary,
                        )
                    except AuthenticationExpiredError:
                        if refreshed:
                            raise
                        self.output("[启动检查] 当前云端凭证与 E 家设备不一致，正在重新捕获当前登录会话凭证。")
                        authentication = CloudAuthenticationService(self._authentication_store).acquire(force=True).authentication
                        provider = EimCloudHistoryProvider(identity, conversations, employees, member_names, authentication)
                        refreshed = True
                        continue
                    pages += 1
                    missing += page.missing_details
                    pagination.append({
                        "server_end": page.server_end,
                        "index_count": page.index_count,
                        "min_message_time": page.min_message_time,
                        "max_message_time": page.max_message_time,
                        "has_more": page.has_more,
                    })
                    for record in page.records:
                        stream.write(json.dumps(record.as_dict(), ensure_ascii=False, separators=(",", ":")) + "\n")
                        txt_stream.write(format_history_txt_line(record))
                        count += 1
                    if not page.has_more:
                        break
                    next_before = int(page.continuation_args["before_time"])
                    next_boundary = tuple(str(value) for value in page.continuation_args["boundary_message_ids"])
                    if next_before == before_time and next_boundary == boundary:
                        raise RuntimeError("历史分页没有进展")
                    before_time, boundary = next_before, next_boundary
            summaries.append({
                "conversation_id": ref.conversation_id,
                "conversation_type": ref.conversation_type,
                "conversation_title": ref.conversation_title,
                "file": relative.as_posix(),
                "txt_file": txt_relative.as_posix(),
                "start_date": instruction.date_range.start_date.isoformat() if instruction.date_range.start_date else None,
                "end_date": instruction.date_range.end_date.isoformat() if instruction.date_range.end_date else None,
                "messages": count,
                "pages": pages,
                "missing_details": missing,
                "pagination": pagination,
                "status": "completed",
            })
        summary_path = output_root / "summary.json"
        _atomic_json(summary_path, {
            "schema_version": "1.0",
            "status": "completed",
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "selected_sessions": len(matched),
            "messages": sum(item["messages"] for item in summaries),
            "sessions": summaries,
        })
        self.output(f"[步骤 4] 历史导出完成：{output_root.resolve()}")
        return output_root
