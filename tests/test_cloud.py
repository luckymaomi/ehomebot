import io
import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from nanhang_history.cloud import CloudHistory
from nanhang_history.models import ConversationRef, DateRange, HistoryQuery, LOCAL_ZONE


class FakeDirectory:
    ref = ConversationRef("personal", "0012", "张三")

    def select_many(self, targets):
        return "account", 99, [self.ref]


class FakeClient:
    def __init__(self):
        self.calls = []

    def post(self, endpoint, payload, stop):
        self.calls.append(endpoint)
        if endpoint == "queryMsgSession":
            return {"msgDetails": [{"msgId": "1", "msgTime": int(datetime(2026, 1, 1, tzinfo=LOCAL_ZONE).timestamp())}], "end": True}
        return [{"dwMsgId": "1", "dwSrcUserId": 12, "dwSendTime": int(datetime(2026, 1, 1, tzinfo=LOCAL_ZONE).timestamp()),
                 "cmsgType": 0, "aszMsgContent": ""}]


class CloudTests(unittest.TestCase):
    def test_streams_nine_fields_and_deduplicates_across_rows(self):
        client = FakeClient()
        service = CloudHistory(FakeDirectory(), lambda _auth: client)
        target = FakeDirectory.ref
        query = HistoryQuery("cloud", DateRange.parse("2026-01-01", "2026-01-01"), (target,))
        stream = io.StringIO()
        seen = set()
        service.export(query, stream, lambda _event: None, threading.Event(), {"username": "account"}, seen)
        service.export(query, stream, lambda _event: None, threading.Event(), {"username": "account"}, seen)
        rows = [json.loads(line) for line in stream.getvalue().splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(tuple(rows[0]), ("conversation_type", "conversation_id", "conversation_title", "sender_id",
                                          "sender_name", "sent_at", "message_id", "message_type", "text"))
        self.assertEqual(rows[0]["message_id"], "1")


if __name__ == "__main__":
    unittest.main()
