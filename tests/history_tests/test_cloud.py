import base64
import io
import json
import sys
import unittest
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from channels.eim.identity import EimIdentity
from core.contracts import ConversationKey
from history.eim.errors import AuthenticationExpiredError, HistoryError
from history.eim.models import ConversationRef, LOCAL_ZONE
from history.eim.protocol import CloudClient
from history.eim.provider import EimCloudHistoryProvider


def _encoded(text):
    return base64.b64encode(bytes(10) + text.encode("utf-8")).decode("ascii")


class FakeClient:
    def __init__(self):
        self.calls = []

    def post(self, endpoint, payload, stop=None):
        self.calls.append((endpoint, payload))
        if endpoint == "queryMsgSession":
            if payload["sessionTime"] == 0:
                return {"msgDetails": [
                    {"msgId": "3", "msgTime": 300},
                    {"msgId": "2", "msgTime": 200},
                ], "end": False}
            return {"msgDetails": [
                {"msgId": "2", "msgTime": 200},
                {"msgId": "1", "msgTime": 100},
            ], "end": True}
        ids = [item["msgId"] for item in payload["msgParams"]]
        return [{
            "dwMsgId": value,
            "dwSrcUserId": 12,
            "dwSendTime": int(value) * 100,
            "cmsgType": 0,
            "aszMsgContent": _encoded(f"message-{value}"),
        } for value in ids]


class _EnvelopeResponse:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self.payload, ensure_ascii=False).encode("utf-8")


class CloudTests(unittest.TestCase):
    def test_provider_reuses_startup_snapshot_and_public_boundary_continuation(self):
        client = FakeClient()
        provider = EimCloudHistoryProvider(
            EimIdentity("account", "99", "账号"),
            (ConversationRef("personal", "12", "张三", role_id=99),),
            {"12": "张三"},
            {},
            {"username": "account"},
            client_factory=lambda _authentication: client,
        )
        key = ConversationKey("personal", "12")

        first = provider.query(key, start=None, end=None, limit=50)
        second = provider.query(key, start=None, end=None, limit=50, **first.continuation_args)

        self.assertEqual([item.message_id for item in first.records], ["2", "3"])
        self.assertEqual([item.sender_name for item in first.records], ["张三", "张三"])
        self.assertEqual(first.continuation_args, {
            "before_time": 200,
            "boundary_message_ids": ["2"],
        })
        self.assertEqual([item.message_id for item in second.records], ["1"])
        self.assertFalse(second.has_more)
        self.assertEqual([call[0] for call in client.calls], [
            "queryMsgSession", "queryRoamingDetail", "queryMsgSession", "queryRoamingDetail",
        ])

    def test_nonzero_business_result_is_not_classified_as_authentication_expired(self):
        class PublicKey:
            def encrypt(self, _value, _padding):
                return b"encrypted"

        with patch("history.eim.protocol._public_key", return_value=PublicKey()):
            client = CloudClient({"username": "account"}, opener=lambda *_args, **_kwargs: _EnvelopeResponse({
                "intRes": 7,
                "msgRes": "普通业务失败",
                "objRes": "",
            }))
        with self.assertRaises(HistoryError) as raised:
            client.post("queryMsgSession", {})
        self.assertEqual(raised.exception.code, "business_error")
        self.assertNotIsInstance(raised.exception, AuthenticationExpiredError)

    def test_http_401_is_the_explicit_authentication_expiry_signal(self):
        class PublicKey:
            def encrypt(self, _value, _padding):
                return b"encrypted"

        error = HTTPError("https://example.invalid", 401, "unauthorized", {}, io.BytesIO())
        with patch("history.eim.protocol._public_key", return_value=PublicKey()):
            client = CloudClient({"username": "account"}, opener=lambda *_args, **_kwargs: (_ for _ in ()).throw(error))
        with self.assertRaises(AuthenticationExpiredError):
            client.post("queryMsgSession", {})

    def test_device_id_mismatch_is_an_authentication_expiry_signal(self):
        class PublicKey:
            def encrypt(self, _value, _padding):
                return b"encrypted"

        with patch("history.eim.protocol._public_key", return_value=PublicKey()):
            client = CloudClient({"username": "account"}, opener=lambda *_args, **_kwargs: _EnvelopeResponse({
                "intRes": 1,
                "msgRes": "14-deviceId匹配不成功，设备已经变更",
                "objRes": "",
            }))
        with self.assertRaises(AuthenticationExpiredError) as raised:
            client.post("queryMsgSession", {})
        self.assertIn("deviceId", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
