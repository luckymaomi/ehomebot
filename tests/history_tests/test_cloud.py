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
from history.eim.protocol import CloudClient, decode_message_text
from history.eim.provider import EimCloudHistoryProvider


def _encoded(text):
    return base64.b64encode(bytes(10) + text.encode("utf-8")).decode("ascii")


def _attachment(header_value, file_name, file_token, tail=b""):
    name = file_name.encode("utf-8")
    token = file_token.encode("ascii")
    raw = (
        int(header_value).to_bytes(4, "big")
        + name
        + bytes(301 - len(name))
        + token
        + bytes(13)
        + tail
    )
    return base64.b64encode(raw).decode("ascii")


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


class RecallClient:
    def __init__(self):
        self.calls = []

    def post(self, endpoint, payload, stop=None):
        self.calls.append((endpoint, payload))
        if endpoint == "queryMsgSession":
            return {"msgDetails": [
                {"msgId": "20", "msgTime": 200},
                {"msgId": "10", "msgTime": 100},
            ], "end": True}
        message_ids = [item["msgId"] for item in payload["msgParams"]]
        if message_ids == ["20"]:
            return [{
                "dwMsgId": "20",
                "dwSrcMsgId": "10",
                "dwSrcUserId": 12,
                "dwSendTime": 200,
                "cmsgType": 50,
                "aszMsgContent": base64.b64encode(bytes(346)).decode("ascii"),
            }]
        if message_ids == ["10"]:
            return [{
                "dwMsgId": "10",
                "dwSrcUserId": 12,
                "dwSendTime": 100,
                "cmsgType": 0,
                "aszMsgContent": _encoded("云端仍可读取的原文"),
            }]
        raise AssertionError(f"意外的详情请求: {message_ids}")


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
    def test_decodes_confirmed_cloud_message_types_to_nine_field_text(self):
        records = {
            "text": {"cmsgType": 0, "aszMsgContent": _encoded("云端正文")},
            "image": {
                "cmsgType": 1,
                "aszMsgContent": _attachment(140103, "sample.jpg", "image-token-0000000000000001"),
            },
            "voice": {
                "cmsgType": 2,
                "aszMsgContent": _attachment(4, "sample.m4a", "voice-token-0000000000000001"),
            },
            "video": {
                "cmsgType": 4,
                "aszMsgContent": _attachment(15980093, "sample.mp4", "video-token-0000000000000001"),
            },
            "quote": {
                "cmsgType": 61,
                "aszMsgContent": _attachment(
                    311,
                    "quote.txt",
                    "quote-token-0000000000000001",
                    bytes(10) + b"0" + "引用后的回复".encode("utf-8") + bytes(2),
                ),
            },
            "combined": {
                "cmsgType": 64,
                "aszMsgContent": _attachment(
                    1250,
                    "combined.txt",
                    "merge-token-0000000000000001",
                    json.dumps(
                        {"simple": "甲：第一条\\r\\n乙：第二条", "title": "甲和乙的聊天记录"},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ).encode("utf-8") + bytes(2),
                ),
            },
        }

        self.assertEqual(decode_message_text(records["text"]), "云端正文")
        self.assertEqual(json.loads(decode_message_text(records["image"])), {
            "type": "image", "file_name": "sample.jpg",
            "file_token": "image-token-0000000000000001", "file_size": 140103,
        })
        self.assertEqual(json.loads(decode_message_text(records["voice"])), {
            "type": "voice", "file_name": "sample.m4a",
            "file_token": "voice-token-0000000000000001", "duration_seconds": 4,
        })
        self.assertEqual(json.loads(decode_message_text(records["video"])), {
            "type": "video", "file_name": "sample.mp4",
            "file_token": "video-token-0000000000000001", "file_size": 15980093,
        })
        self.assertEqual(json.loads(decode_message_text(records["quote"])), {
            "type": "quote", "file_name": "quote.txt",
            "file_token": "quote-token-0000000000000001", "file_size": 311,
            "reply_text": "引用后的回复",
        })
        self.assertEqual(json.loads(decode_message_text(records["combined"])), {
            "type": "combined_forward", "file_name": "combined.txt",
            "file_token": "merge-token-0000000000000001", "file_size": 1250,
            "title": "甲和乙的聊天记录", "summary": "甲：第一条\\r\\n乙：第二条",
        })

    def test_recall_contains_cloud_source_id_and_available_original_text(self):
        source = {"cmsgType": 0, "aszMsgContent": _encoded("已撤回的云端原文")}
        recall = {
            "cmsgType": 50,
            "dwSrcMsgId": "123456789",
            "aszMsgContent": base64.b64encode(bytes(346)).decode("ascii"),
        }

        self.assertEqual(json.loads(decode_message_text(recall)), {
            "type": "recall", "source_message_id": "123456789",
        })
        self.assertEqual(json.loads(decode_message_text({
            "cmsgType": 50,
            "dwSrcMsgId": "123456789",
        })), {
            "type": "recall", "source_message_id": "123456789",
        })
        self.assertEqual(json.loads(decode_message_text(recall, source)), {
            "type": "recall", "source_message_id": "123456789",
            "source_message_type": 0, "source_text": "已撤回的云端原文",
        })

        source["dwSrcUserId"] = 42
        self.assertEqual(json.loads(decode_message_text(recall, source))["source_sender_id"], "42")

    def test_provider_refetches_recalled_source_from_cloud_index(self):
        client = RecallClient()
        provider = EimCloudHistoryProvider(
            EimIdentity("account", "99", "账号"),
            (ConversationRef("personal", "12", "张三", role_id=99),),
            {"12": "张三"},
            {},
            {"username": "account"},
            client_factory=lambda _authentication: client,
        )

        page = provider.query(
            ConversationKey("personal", "12"),
            start=None,
            end=None,
            limit=50,
            boundary_message_ids=("10",),
        )

        self.assertEqual([item.message_id for item in page.records], ["20"])
        self.assertEqual(json.loads(page.records[0].text), {
            "type": "recall",
            "source_message_id": "10",
            "source_message_type": 0,
            "source_text": "云端仍可读取的原文",
            "source_sender_id": "12",
            "source_sender_name": "张三",
        })
        self.assertEqual([call[0] for call in client.calls], [
            "queryMsgSession", "queryRoamingDetail", "queryRoamingDetail",
        ])
        self.assertEqual(client.calls[-1][1]["msgParams"], [{"msgId": "10", "msgTime": 100}])

    def test_unknown_or_malformed_cloud_payload_stays_empty(self):
        self.assertEqual(decode_message_text({"cmsgType": 1, "aszMsgContent": "bad"}), "")
        self.assertEqual(decode_message_text({
            "cmsgType": 99,
            "aszMsgContent": base64.b64encode(b"unknown").decode("ascii"),
        }), "")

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
