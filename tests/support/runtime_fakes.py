import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from channels.fake import CallbackOutboundSender
from ai.contracts import ProviderResponse, ToolCall
from core.contracts import Attachment, ConversationKey, DeliveryResult
from features.content import ContentProviderError
from features.registry import EntertainmentRegistry
from policy.config import AllowlistEntry, KeywordRule
from tests.support.runtime_factory import make_message, make_runtime
from ai.providers.fake import FakeAIProvider
from history.contracts import HistoryPage, HistoryRecord
from history.features import RecallResult
from universal_query.contracts import UniversalQueryResult


class FakeContentProvider:
    def __init__(self, value: str):
        self.value, self.calls = value, 0

    def fetch(self) -> str:
        self.calls += 1
        return self.value


class ParameterizedContentProvider(FakeContentProvider):
    def __init__(self, value: str):
        super().__init__(value)
        self.arguments = []

    def fetch_for(self, argument: str) -> str:
        self.calls += 1
        self.arguments.append(argument)
        return f"{self.value}：{argument}"


class FailingContentProvider:
    def __init__(self, message: str):
        self.message, self.calls = message, 0

    def fetch(self) -> str:
        self.calls += 1
        raise ContentProviderError(self.message)


class RecordingHistoryProvider:
    def __init__(self, *, error: Exception | None = None):
        self.error = error
        self.calls = []

    def query(self, conversation, **arguments):
        self.calls.append((conversation, arguments))
        if self.error is not None:
            raise self.error
        return HistoryPage((), False)


class PagedHistoryProvider:
    def __init__(self, records, *, page_size=2):
        self.records = tuple(records)
        self.page_size = page_size
        self.calls = []

    def query(self, conversation, **arguments):
        self.calls.append((conversation, arguments))
        page_index = int(arguments.get("before_time", 0))
        start = page_index * self.page_size
        page_records = self.records[start:start + self.page_size]
        has_more = start + self.page_size < len(self.records)
        continuation = {"before_time": page_index + 1, "boundary_message_ids": []} if has_more else {}
        return HistoryPage(
            page_records,
            has_more,
            continuation,
            server_end=not has_more,
            index_count=len(page_records),
        )


class RecordingHistoryFeatures:
    def __init__(self, *, report="统计结果", recovered=None, error=None):
        self.report = report
        self.recovered = recovered
        self.error = error
        self.activity_calls = []
        self.recall_calls = []

    def activity_report(self, conversation, **arguments):
        self.activity_calls.append((conversation, arguments))
        if self.error:
            raise self.error
        return self.report

    def recover_recall(self, message):
        self.recall_calls.append(message)
        if self.error:
            raise self.error
        return self.recovered


def _history_record(index: int, text: str) -> HistoryRecord:
    return HistoryRecord(
        "personal",
        "p",
        "测试会话",
        "u",
        "测试用户",
        datetime(2026, 9, 1, tzinfo=timezone.utc) + timedelta(minutes=index),
        f"history-{index}",
        0,
        text,
    )
