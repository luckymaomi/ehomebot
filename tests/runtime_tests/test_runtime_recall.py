import unittest

from tests.support.runtime_fakes import (
    ConversationKey,
    DeliveryResult,
    FailingContentProvider,
    FakeContentProvider,
    RecallResult,
    RecordingHistoryFeatures,
    make_message,
    make_runtime,
)
class RuntimeRecallTests(unittest.TestCase):
    def test_history_switch_does_not_disable_anti_recall(self):
        recovered = RecallResult("u1", "张三", "source", 0, "云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        qinghua = FakeContentProvider("撤回后情话")
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            qinghua_provider=qinghua,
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
        self.assertEqual(qinghua.calls, 1)
        self.assertEqual(len(sender.requests), 2)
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
        qinghua = FakeContentProvider("撤回后情话")
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            qinghua_provider=qinghua,
            runtime_options={"anti_recall_enabled": True},
        )
        key = ConversationKey("group", "g")

        result = runtime.handle(make_message("recall-enabled", key, "", sender="u1", message_type="50"))

        self.assertEqual(result.route, "anti_recall")
        self.assertEqual(result.replies, (
            "检测到 张三 撤回了一条消息，内容为：云端原文。撤回无效，已截图保存",
            "撤回后情话",
        ))
        self.assertEqual(features.recall_calls[0].message_id, "recall-enabled")
        self.assertEqual(fake.requests, [])
        self.assertEqual(qinghua.calls, 1)
        self.assertEqual([request.conversation for request in sender.requests], [key, key])
        self.assertNotEqual(sender.requests[0].delivery_id, sender.requests[1].delivery_id)
        self.assertEqual(
            [request.source_message_id for request in sender.requests],
            ["recall-enabled:reply:1", "recall-enabled:reply:2"],
        )

    def test_operator_recall_also_triggers_anti_recall_for_owner_testing(self):
        recovered = RecallResult("bot", "机器人本人", "source", 0, "本人撤回的云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        qinghua = FakeContentProvider("本人撤回后的情话")
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            qinghua_provider=qinghua,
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
            "本人撤回后的情话",
        ))
        self.assertEqual(len(features.recall_calls), 1)
        self.assertEqual(fake.requests, [])
        self.assertEqual(qinghua.calls, 1)
        self.assertEqual([request.conversation for request in sender.requests], [key, key])

    def test_operator_group_recall_replies_in_same_allowlisted_group(self):
        recovered = RecallResult("bot", "机器人本人", "source", 0, "本人在群内撤回的云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        qinghua = FakeContentProvider("群内撤回后的情话")
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            qinghua_provider=qinghua,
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
        self.assertEqual(result.replies[-1], "群内撤回后的情话")
        self.assertEqual(qinghua.calls, 1)
        self.assertEqual([request.conversation for request in sender.requests], [key, key])

    def test_anti_recall_keeps_first_notice_when_qinghua_fails(self):
        recovered = RecallResult("u1", "张三", "source", 0, "云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        qinghua = FailingContentProvider("情话服务暂时不可用，发送“菜单”查看所有功能。")
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            qinghua_provider=qinghua,
            runtime_options={"anti_recall_enabled": True},
        )

        result = runtime.handle(make_message(
            "recall-qinghua-failed",
            ConversationKey("personal", "p"),
            "",
            sender="u1",
            message_type="50",
        ))

        self.assertEqual(result.status, "completed")
        self.assertEqual(result.replies, (
            "检测到 张三 撤回了一条消息，内容为：云端原文。撤回无效，已截图保存",
        ))
        self.assertEqual(qinghua.calls, 1)
        self.assertEqual(len(sender.requests), 1)
        self.assertEqual(fake.requests, [])

    def test_anti_recall_does_not_fetch_qinghua_when_first_notice_delivery_fails(self):
        recovered = RecallResult("u1", "张三", "source", 0, "云端原文")
        features = RecordingHistoryFeatures(recovered=recovered)
        qinghua = FakeContentProvider("不应请求的情话")
        runtime, fake, sender = make_runtime(
            self,
            history_features=features,
            qinghua_provider=qinghua,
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
        self.assertEqual(qinghua.calls, 0)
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
