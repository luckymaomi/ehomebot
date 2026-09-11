import unittest

from tests.support.runtime_fakes import (
    ConversationKey,
    DeliveryResult,
    RecallResult,
    RecordingHistoryFeatures,
    make_message,
    make_runtime,
)
class RuntimeRecallTests(unittest.TestCase):
    def test_history_switch_does_not_disable_anti_recall(self):
        recovered = RecallResult("u1", "张三", "source", 0, "云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={"history_enabled": False, "anti_recall_enabled": True},
        )

        result = runtime.handle(make_message(
            "history-disabled-recall",
            ConversationKey("group", "g"),
            "",
            sender="bot",
            origin="operator",
            message_type="50",
        ))

        self.assertEqual(result.route, "anti_recall")
        self.assertEqual(len(features.recall_calls), 1)
        self.assertEqual(len(sender.requests), 1)
        self.assertEqual(fake.requests, [])

    def test_anti_recall_can_be_disabled_and_never_calls_ai(self):
        features = RecordingHistoryFeatures()
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={"anti_recall_enabled": False},
        )

        result = runtime.handle(make_message(
            "recall-disabled", ConversationKey("group", "g"), "", message_type="50",
        ))

        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "anti_recall_disabled")
        self.assertEqual(features.recall_calls, [])
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_enabled_anti_recall_replies_in_same_allowlisted_conversation(self):
        recovered = RecallResult("u1", "张三", "source", 0, "云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={
                "anti_recall_enabled": True,
                "anti_recall_notice": "【{sender}】撤回：{source_text}",
            },
        )
        key = ConversationKey("group", "g")

        result = runtime.handle(make_message("recall-enabled", key, "", sender="u1", message_type="50"))

        self.assertEqual(result.route, "anti_recall")
        self.assertEqual(result.replies, (
            "【张三】撤回：云端原文",
        ))
        self.assertEqual(features.recall_calls[0].message_id, "recall-enabled")
        self.assertEqual(fake.requests, [])
        self.assertEqual([request.conversation for request in sender.requests], [key])
        self.assertEqual(
            [request.source_message_id for request in sender.requests],
            ["recall-enabled:reply:1"],
        )

    def test_operator_recall_also_triggers_anti_recall_for_owner_testing(self):
        recovered = RecallResult("bot", "机器人本人", "source", 0, "本人撤回的云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={"anti_recall_enabled": True},
        )
        key = ConversationKey("personal", "p")

        result = runtime.handle(make_message(
            "operator-recall",
            key,
            "",
            sender="bot",
            origin="operator",
            message_type="50",
        ))

        self.assertEqual(result.route, "anti_recall")
        self.assertEqual(result.replies, (
            "检测到 机器人本人 撤回了一条消息，内容为：本人撤回的云端原文。撤回无效，已截图保存",
        ))
        self.assertEqual(len(features.recall_calls), 1)
        self.assertEqual(fake.requests, [])
        self.assertEqual([request.conversation for request in sender.requests], [key])

    def test_operator_group_recall_replies_in_same_allowlisted_group(self):
        recovered = RecallResult("bot", "机器人本人", "source", 0, "本人在群内撤回的云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={"anti_recall_enabled": True},
        )
        key = ConversationKey("group", "g")

        result = runtime.handle(make_message(
            "operator-group-recall",
            key,
            "",
            sender="bot",
            origin="operator",
            message_type="50",
        ))

        self.assertEqual(result.route, "anti_recall")
        self.assertEqual(len(features.recall_calls), 1)
        self.assertEqual(fake.requests, [])
        self.assertEqual(result.replies, ("检测到 机器人本人 撤回了一条消息，内容为：本人在群内撤回的云端原文。撤回无效，已截图保存",))
        self.assertEqual([request.conversation for request in sender.requests], [key])

    def test_anti_recall_stops_when_first_notice_delivery_fails(self):
        recovered = RecallResult("u1", "张三", "source", 0, "云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={"anti_recall_enabled": True},
        )
        sender.callback = lambda request: DeliveryResult(
            "failed",
            request.delivery_id,
            error="发送失败",
        )

        result = runtime.handle(make_message(
            "recall-notice-failed",
            ConversationKey("personal", "p"),
            "",
            sender="u1",
            message_type="50",
        ))

        self.assertEqual(result.status, "delivery_failed")
        self.assertEqual(len(sender.requests), 1)
        self.assertEqual(fake.requests, [])

    def test_automation_recall_echo_never_triggers_anti_recall(self):
        features = RecordingHistoryFeatures(recovered=RecallResult("bot", "机器人本人", "source", 0, "原文"))
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={"anti_recall_enabled": True},
        )

        result = runtime.handle(make_message(
            "automation-recall",
            ConversationKey("personal", "p"),
            "",
            sender="bot",
            origin="automation",
            message_type="50",
        ))

        self.assertEqual(result.reason, "automation_echo")
        self.assertEqual(features.recall_calls, [])
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_anti_recall_never_bypasses_allowlist(self):
        features = RecordingHistoryFeatures(recovered=RecallResult("u", "甲", "source", 0, "原文"))
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={"anti_recall_enabled": True},
        )

        result = runtime.handle(make_message(
            "recall-denied", ConversationKey("personal", "outside"), "", message_type="50",
        ))

        self.assertEqual(result.reason, "not_whitelisted")
        self.assertEqual(features.recall_calls, [])
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_anti_recall_without_cloud_source_stays_silent(self):
        features = RecordingHistoryFeatures(recovered=None)
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            runtime_options={"anti_recall_enabled": True},
        )

        result = runtime.handle(make_message(
            "recall-missing", ConversationKey("personal", "p"), "", message_type="50",
        ))

        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "recall_source_unavailable")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])
