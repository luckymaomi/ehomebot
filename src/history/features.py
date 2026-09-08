from __future__ import annotations

import json
import threading
import time
from collections import Counter, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from core.contracts import CanonicalMessage, ConversationKey
from history.reader import collect_history_records


@dataclass(frozen=True, slots=True)
class RecallResult:
    sender_id: str
    sender_name: str
    source_message_id: str
    source_message_type: int | str
    source_text: str
    recall_message_id: str = ""

    @property
    def notice(self) -> str:
        sender = self.sender_name.strip() or self.sender_id or "未知发送人"
        return f"检测到 {sender} 撤回了一条消息，内容为：{self.source_text}。撤回无效，已截图保存"


class CloudHistoryFeatures:
    """Deterministic group statistics and recall recovery over cloud history."""

    def __init__(
        self,
        provider,
        *,
        stats_days: int = 7,
        recall_attempts: int = 5,
        recall_retry_seconds: float = 1.0,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] | None = None,
    ):
        self.provider = provider
        self.stats_days = min(180, max(1, int(stats_days)))
        self.recall_attempts = max(1, int(recall_attempts))
        self.recall_retry_seconds = max(0.0, float(recall_retry_seconds))
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.sleep = sleep or time.sleep
        self._recall_lock = threading.Lock()
        self._consumed_recall_ids: set[tuple[str, str]] = set()
        self._consumed_recall_order: deque[tuple[str, str]] = deque()

    def activity_report(
        self,
        conversation: ConversationKey,
        *,
        descending: bool,
        exclude_message_id: str = "",
    ) -> str:
        if conversation.conversation_type != "group":
            raise ValueError("群聊发言统计只支持群会话")
        end = self.clock() + timedelta(seconds=1)
        start = end - timedelta(days=self.stats_days)
        collection = collect_history_records(
            self.provider,
            conversation,
            start=start,
            end=end,
            limit=100,
            exclude_message_ids={exclude_message_id} if exclude_message_id else set(),
        )
        counts: Counter[str] = Counter()
        names: dict[str, str] = {}
        for record in collection.records:
            if _message_type(record.message_type) == 50:
                continue
            sender_id = str(record.sender_id or "").strip()
            if not sender_id:
                continue
            counts[sender_id] += 1
            sender_name = str(record.sender_name or "").strip()
            if sender_name:
                names[sender_id] = sender_name
        title = "龙王榜" if descending else "潜水榜"
        if not counts:
            return f"近{self.stats_days}天{title}：暂无发言记录。"
        rows = [(sender_id, names.get(sender_id) or sender_id, count) for sender_id, count in counts.items()]
        rows.sort(key=lambda item: ((-item[2] if descending else item[2]), item[1], item[0]))
        lines = [f"近{self.stats_days}天{title}："]
        lines.extend(
            f"{position}. {sender_name}：{count}条"
            for position, (_sender_id, sender_name, count) in enumerate(rows[:10], 1)
        )
        return "\n".join(lines)

    def recover_recall(self, event: CanonicalMessage) -> RecallResult | None:
        for attempt in range(self.recall_attempts):
            try:
                result = self._recover_once(event)
            except InterruptedError:
                raise
            except Exception:
                if attempt + 1 >= self.recall_attempts:
                    raise
            else:
                if result is not None:
                    return result
            if attempt + 1 < self.recall_attempts:
                self.sleep(self.recall_retry_seconds)
        return None

    def _recover_once(self, event: CanonicalMessage) -> RecallResult | None:
        page = self.provider.query(
            event.conversation,
            start=event.sent_at - timedelta(days=1),
            end=self.clock() + timedelta(seconds=5),
            limit=100,
            before_time=0,
            boundary_message_ids=(),
            sender_id="",
            sender_name="",
            stop=None,
        )
        candidate = self._select_recall(event, page.records)
        if candidate is not None:
            parsed = _recall_payload(candidate.text)
            result = self._recall_result(event.conversation, candidate, parsed, page.records)
            if result is not None:
                return result
            collection = collect_history_records(
                self.provider,
                event.conversation,
                start=event.sent_at - timedelta(days=1),
                end=self.clock() + timedelta(seconds=5),
                limit=100,
            )
            cloud_candidate = next(
                (record for record in collection.records if record.message_id == candidate.message_id),
                candidate,
            )
            result = self._recall_result(
                event.conversation,
                cloud_candidate,
                _recall_payload(cloud_candidate.text),
                collection.records,
            )
            if result is not None:
                return result
        return None

    def _recall_result(self, conversation, candidate, parsed, records) -> RecallResult | None:
        source_message_id = str(parsed.get("source_message_id") or "")
        source = next(
            (record for record in records if record.message_id == source_message_id),
            None,
        )
        source_text = str(parsed.get("source_text") or (source.text if source is not None else ""))
        if not source_text:
            return None
        key = (conversation.value, candidate.message_id)
        with self._recall_lock:
            if key in self._consumed_recall_ids:
                return None
            self._consumed_recall_ids.add(key)
            self._consumed_recall_order.append(key)
            if len(self._consumed_recall_order) > 4096:
                self._consumed_recall_ids.discard(self._consumed_recall_order.popleft())
        sender_id = str(parsed.get("source_sender_id") or (source.sender_id if source is not None else candidate.sender_id) or "")
        sender_name = str(parsed.get("source_sender_name") or (source.sender_name if source is not None else ""))
        if not sender_name and sender_id == str(candidate.sender_id or ""):
            sender_name = str(candidate.sender_name or "")
        return RecallResult(
            sender_id,
            sender_name,
            source_message_id,
            parsed.get("source_message_type", source.message_type if source is not None else ""),
            source_text,
            candidate.message_id,
        )

    def _select_recall(self, event: CanonicalMessage, records) -> object | None:
        recalls = []
        for record in records:
            if _message_type(record.message_type) != 50:
                continue
            parsed = _recall_payload(record.text)
            if not parsed.get("source_message_id"):
                continue
            key = (event.conversation.value, record.message_id)
            with self._recall_lock:
                if key in self._consumed_recall_ids:
                    continue
            if record.message_id == event.message_id:
                return record
            recall_sender_id = str(record.sender_id or "")
            if recall_sender_id and recall_sender_id != event.actor.actor_id:
                continue
            distance = abs(record.sent_at.timestamp() - event.sent_at.timestamp())
            if distance <= 120:
                recalls.append((distance, -record.sent_at.timestamp(), record.message_id, record))
        return min(recalls, default=None, key=lambda item: item[:3])[3] if recalls else None


def _recall_payload(text: str) -> dict[str, object]:
    try:
        value = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) and value.get("type") == "recall" else {}


def _message_type(value: object) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
