from __future__ import annotations

import collections
import json
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from channels.eim.errors import EimSendError
from core.contracts import ConversationKey
from history.eim.snapshot import connect_snapshot, discover_account_root


ACK_PATTERN = re.compile(r"SendMsgAck.*?msgID:\s*(\d+)\s*,\s*result:\s*(-?\d+)")
BUILD_PATTERN = re.compile(r"buildSendMsgReq.*?msgID:\s*(\d+)")


@dataclass(frozen=True, slots=True)
class NativeRouteState:
    target_name: str
    current_user_id: int
    sender_role_type: int
    sender_role_id: int
    epoch: int
    latest_message_id: int
    latest_send_time: int
    recipient_id: int | None
    session_id: str
    existing_message_ids: frozenset[int]


@dataclass(frozen=True, slots=True)
class NativeSendSpec:
    request_id: str
    message_id: str
    target_name: str
    script_payload: dict[str, object]


@dataclass(frozen=True, slots=True)
class AckCursor:
    path: Path
    offset: int


@dataclass(frozen=True, slots=True)
class AckEvidence:
    message_id: str
    builder_count: int
    ack_count: int
    ack_result: int


class SnapshotRouteLoader:
    def __init__(self, account_root: str | Path | None = None):
        self.account_root = Path(account_root) if account_root else None
        self._routes: dict[str, NativeRouteState] | None = None
        self._guard = threading.Lock()

    def warmup(self) -> None:
        self._load(force=False)

    def __call__(self, conversation: ConversationKey) -> NativeRouteState:
        routes = self._load(force=False)
        route = routes.get(conversation.value)
        if route is None:
            route = self._load(force=True).get(conversation.value)
        if route is None:
            raise EimSendError(f"当前账号不存在会话 {conversation.value}", retryable=False)
        if conversation.conversation_type == "personal" and route.recipient_id is None:
            raise EimSendError("个人会话 ID 不是有效数字", retryable=False)
        return route

    def _load(self, *, force: bool) -> dict[str, NativeRouteState]:
        with self._guard:
            if self._routes is not None and not force:
                return self._routes
            self._routes = self._read_routes()
            return self._routes

    def _read_routes(self) -> dict[str, NativeRouteState]:
        account_root = self.account_root or discover_account_root()
        self.account_root = account_root
        message_db = connect_snapshot(account_root / "db" / "msg.db")
        contact_db = connect_snapshot(account_root / "db" / "contact.db")
        user_db = connect_snapshot(account_root.parent / "userdb" / "user.db")
        try:
            login = _unique(
                user_db.execute(
                    "SELECT eid_, ucode FROM t_login_user "
                    "WHERE timestamp = (SELECT MAX(timestamp) FROM t_login_user)"
                ).fetchall(),
                "当前登录账号",
            )
            if str(login["ucode"]) != account_root.name:
                raise EimSendError("最新账号数据库与当前登录账号目录不一致", retryable=False)
            current_user_id = int(login["eid_"])
            message_state = _message_id_state(message_db, current_user_id)
            employees = {
                str(row["eid_"]): str(row["name"] or "")
                for row in contact_db.execute("SELECT eid_, name FROM t_emps")
            }
            selected_sessions: dict[str, tuple[object, bool]] = {}
            for session in contact_db.execute(
                "SELECT sid_, uid_, type, title FROM t_session "
                "WHERE type IN (0, 1) AND (uid_ = ? OR (type = 0 AND sid_ = ?))",
                (current_user_id, current_user_id),
            ):
                session_id = str(session["sid_"])
                conversation_type = "personal" if int(session["type"]) == 0 else "group"
                key = f"{conversation_type}:{session_id}"
                # Some client snapshots contain two personal rows for the same
                # self-chat SID. Prefer the row owned by the current account;
                # the SID is the stable routing key, so the duplicate is not a
                # second conversation.
                preferred = (
                    conversation_type == "personal"
                    and session_id == str(current_user_id)
                    and int(session["uid_"] or 0) == current_user_id
                )
                previous = selected_sessions.get(key)
                if previous is not None:
                    if preferred and not previous[1]:
                        selected_sessions[key] = (session, True)
                    continue
                selected_sessions[key] = (session, preferred)

            routes: dict[str, NativeRouteState] = {}
            for key, (session, _preferred) in selected_sessions.items():
                session_id = str(session["sid_"])
                conversation_type = "personal" if int(session["type"]) == 0 else "group"
                target_name = str(session["title"] or "")
                recipient_id = None
                if conversation_type == "personal":
                    recipient_id = int(session_id) if session_id.isdigit() else None
                    target_name = employees.get(session_id) or target_name
                routes[key] = NativeRouteState(
                    target_name=target_name,
                    current_user_id=current_user_id,
                    sender_role_type=message_state["sender_role_type"],
                    sender_role_id=message_state["sender_role_id"],
                    epoch=message_state["epoch"],
                    latest_message_id=message_state["latest_message_id"],
                    latest_send_time=message_state["latest_send_time"],
                    recipient_id=recipient_id,
                    session_id=session_id,
                    existing_message_ids=message_state["existing_message_ids"],
                )
            if not routes:
                raise EimSendError("当前账号没有可用会话", retryable=False)
            return routes
        finally:
            message_db.close()
            contact_db.close()
            user_db.close()


class NativeMessageFactory:
    def __init__(
        self,
        *,
        account_root: str | Path | None = None,
        route_loader: Callable[[ConversationKey], NativeRouteState] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.route_loader = route_loader or SnapshotRouteLoader(account_root)
        self.clock = clock
        self._last_message_id = 0
        self._last_sequence = -1
        self._epoch: int | None = None
        self._lock = threading.Lock()

    def warmup(self) -> None:
        warmup = getattr(self.route_loader, "warmup", None)
        if warmup:
            warmup()

    def observe_message_id(self, value: object) -> None:
        try:
            message_id = int(str(value))
        except (TypeError, ValueError):
            return
        if message_id < 1:
            return
        with self._lock:
            if message_id > self._last_message_id:
                self._last_message_id = message_id
                self._last_sequence = message_id & 0xFF

    def build(self, conversation: ConversationKey, text: str, request_id: str) -> NativeSendSpec:
        content = str(text)
        if not content:
            raise EimSendError("发送正文不能为空", retryable=False)
        payload_bytes = bytes(10) + content.encode("utf-8")
        if len(payload_bytes) > 0x707:
            raise EimSendError("正文超过 SENDMSG 文本容量", retryable=False)

        with self._lock:
            route = self.route_loader(conversation)
            now = int(self.clock())
            if now < route.latest_send_time:
                raise EimSendError("系统时间早于消息 ID 主族的最近记录", retryable=False)
            high_water = max(route.latest_message_id, self._last_message_id)
            if (
                self._last_sequence >= 0
                and self._last_message_id >= route.latest_message_id
                and self._epoch in {None, route.epoch}
            ):
                sequence_value = self._last_sequence + 1
            else:
                sequence_value = (route.latest_message_id & 0xFF) + 1
            for _ in range(0x10000):
                send_time = now + sequence_value // 256
                sequence = sequence_value & 0xFF
                message_id = ((route.epoch + send_time) << 8) | sequence
                if message_id > high_water and message_id not in route.existing_message_ids:
                    break
                sequence_value += 1
            else:
                raise EimSendError("消息 ID 序列没有可用值", retryable=False)
            self._last_message_id = message_id
            self._last_sequence = sequence
            self._epoch = route.epoch

            message: dict[str, object] = {
                "senderID": route.current_user_id,
                "senderRoleType": route.sender_role_type,
                "senderRoleID": route.sender_role_id,
                "recverRoleType": 0,
                "msgID": str(message_id),
                "sessionType": 0 if conversation.conversation_type == "personal" else 1,
                "msgType": 0,
                "readEcho": 1,
                "allReply": 0,
                "srcMsgID": "0",
                "sendTime": send_time,
                "msgTotal": 0,
                "msgSeq": 0,
                "msgLen": len(payload_bytes),
                "aszMessage": payload_bytes.hex(),
                "isAtMsg": False,
                "atUserArry": [],
            }
            if conversation.conversation_type == "personal":
                message["recverID"] = route.recipient_id
            else:
                message["sessionID"] = route.session_id
            json_bytes = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            script_payload = {
                "requestId": request_id,
                "messageId": str(message_id),
                "expectedKind": conversation.conversation_type,
                "expectedSender": route.current_user_id,
                "expectedRecipient": route.recipient_id,
                "expectedSession": route.session_id if conversation.conversation_type == "group" else None,
                "expectedMessageLength": len(payload_bytes) + 1,
                "jsonHex": json_bytes.hex(),
            }
            return NativeSendSpec(request_id, str(message_id), route.target_name, script_payload)


class ClientLogAckVerifier:
    def __init__(
        self,
        *,
        account_root: str | Path | None = None,
        log_path: str | Path | None = None,
        poll_seconds: float = 0.05,
        settle_seconds: float = 0.15,
    ):
        self.account_root = Path(account_root) if account_root else None
        self.log_path = Path(log_path) if log_path else None
        self.poll_seconds = max(0.001, float(poll_seconds))
        self.settle_seconds = max(0.0, float(settle_seconds))

    def arm(self) -> AckCursor:
        path = self._current_log_path()
        if not path.is_file():
            raise EimSendError(f"当前 eIM 日志不存在：{path}", retryable=True)
        return AckCursor(path, path.stat().st_size)

    def verify(
        self,
        cursor: AckCursor,
        message_id: str,
        timeout: float,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> AckEvidence:
        deadline = time.monotonic() + max(0.001, float(timeout))
        success_at = None
        while time.monotonic() < deadline:
            if cancelled and cancelled():
                raise EimSendError("E 家常驻会话已停止", retryable=False)
            try:
                size = cursor.path.stat().st_size
                if size < cursor.offset:
                    raise EimSendError("E 家日志在发送核验期间被截断", retryable=False)
                with cursor.path.open("rb") as stream:
                    stream.seek(cursor.offset)
                    value = stream.read().decode("gb18030", errors="replace")
            except OSError as exc:
                raise EimSendError(f"无法读取 E 家发送日志：{exc}", retryable=False) from exc

            builders = [match.group(1) for match in BUILD_PATTERN.finditer(value) if match.group(1) == message_id]
            acknowledgements = [
                int(match.group(2))
                for match in ACK_PATTERN.finditer(value)
                if match.group(1) == message_id
            ]
            if len(builders) > 1 or len(acknowledgements) > 1:
                raise EimSendError(f"消息 ID {message_id} 未取得唯一 builder/ACK", retryable=False)
            if acknowledgements and acknowledgements[0] != 0:
                raise EimSendError(
                    f"消息 ID {message_id} 的 SendMsgAck result:{acknowledgements[0]}",
                    retryable=False,
                )
            if len(builders) == 1 and acknowledgements == [0]:
                if success_at is None:
                    success_at = time.monotonic()
                if time.monotonic() - success_at >= self.settle_seconds:
                    return AckEvidence(message_id, 1, 1, 0)
            time.sleep(min(self.poll_seconds, max(0.0, deadline - time.monotonic())))
        raise EimSendError(
            f"消息 ID {message_id} 未在限时内取得唯一 buildSendMsgReq 和 SendMsgAck result:0",
            retryable=False,
        )

    def _current_log_path(self) -> Path:
        if self.log_path is not None:
            return self.log_path
        account_root = self.account_root or discover_account_root()
        return account_root.parent / "log" / f"{datetime.now():%Y%m%d}.log"


def _unique(rows: list[object], description: str):
    if len(rows) != 1:
        raise EimSendError(f"{description} 必须唯一匹配，当前为 {len(rows)} 条", retryable=False)
    return rows[0]


def _message_id_state(message_db, current_user_id: int) -> dict[str, object]:
    rows = message_db.execute(
        "SELECT CAST(msgid_ AS INTEGER) AS msgid, msgTime, senderRoleType, senderRoleID, msgSendType "
        "FROM t_msg_records WHERE senderID = ? AND msgTime > 0 AND CAST(msgid_ AS INTEGER) > 0 "
        "ORDER BY msgTime DESC, CAST(msgid_ AS INTEGER) DESC",
        (current_user_id,),
    ).fetchall()
    # Mobile sync belongs to a different device sequence even when senderID
    # matches. Keep all known IDs for collision checks, but recover the desktop
    # epoch, high water and role only from actual desktop sends.
    desktop_rows = [row for row in rows if row["msgSendType"] == 0]
    if not desktop_rows:
        raise EimSendError("当前发送者没有可用于恢复消息 ID 的桌面发送记录", retryable=False)
    epochs = collections.Counter((int(row["msgid"]) >> 8) - int(row["msgTime"]) for row in desktop_rows)
    ranked = epochs.most_common(2)
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        raise EimSendError("消息 ID 主纪元出现并列，拒绝生成", retryable=False)
    epoch, evidence_count = ranked[0]
    family = [row for row in desktop_rows if abs(((int(row["msgid"]) >> 8) - int(row["msgTime"])) - epoch) <= 2]
    if evidence_count < 3 or not family:
        raise EimSendError("消息 ID 主纪元证据不足", retryable=False)
    latest = max(family, key=lambda row: (int(row["msgTime"]), int(row["msgid"])))
    recent_roles = collections.Counter(
        (int(row["senderRoleType"]), int(row["senderRoleID"]))
        for row in family[:50]
        if row["senderRoleType"] is not None and row["senderRoleID"] is not None
    ).most_common(2)
    if not recent_roles or (len(recent_roles) > 1 and recent_roles[0][1] == recent_roles[1][1]):
        raise EimSendError("当前发送者最近角色字段没有唯一众数", retryable=False)
    (sender_role_type, sender_role_id), role_evidence_count = recent_roles[0]
    if sender_role_id != current_user_id or role_evidence_count < 3:
        raise EimSendError("当前发送者最近角色字段与登录账号不一致或证据不足", retryable=False)
    return {
        "epoch": int(epoch),
        "latest_message_id": int(latest["msgid"]),
        "latest_send_time": int(latest["msgTime"]),
        "sender_role_id": sender_role_id,
        "sender_role_type": sender_role_type,
        "existing_message_ids": frozenset(int(row["msgid"]) for row in rows),
    }
