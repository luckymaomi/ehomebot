import unittest
from datetime import timedelta, timezone

from tests.support.runtime_fakes import (
    AllowlistEntry,
    ConversationKey,
    FakeAIProvider,
    KeywordRule,
    UniversalQueryResult,
    make_message,
    make_runtime,
)
class RuntimeRoutingTests(unittest.TestCase):
    def test_personal_ai_requires_question_prefix_for_remote_and_operator_messages(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("personal", "p")

        remote_ignored = runtime.handle(make_message("remote-plain", key, "普通消息"))
        operator_ignored = runtime.handle(make_message("operator-plain", key, "普通消息", origin="operator"))
        remote_question = runtime.handle(make_message("remote-question", key, "问 对方问题"))
        operator_question = runtime.handle(make_message("operator-question", key, "问 本人问题", origin="operator"))

        self.assertEqual(remote_ignored.reason, "ai_question_required")
        self.assertEqual(operator_ignored.reason, "ai_question_required")
        self.assertEqual((remote_question.route, operator_question.route), ("ai", "ai"))
        self.assertEqual([request.messages[-1].content for request in fake.requests], ["对方问题", "本人问题"])
        self.assertEqual([request.text for request in sender.requests], ["AI 回复", "AI 回复"])

    def test_group_ai_requires_question_prefix_for_remote_and_operator_messages_without_mention(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("group", "g")

        remote_ignored = runtime.handle(make_message("group-remote-plain", key, "群消息"))
        operator_ignored = runtime.handle(make_message("group-operator-plain", key, "群消息", origin="operator"))
        remote_question = runtime.handle(make_message("group-remote-question", key, "问 对方问题"))
        operator_question = runtime.handle(make_message("group-operator-question", key, "问 本人问题", origin="operator"))

        self.assertEqual(remote_ignored.reason, "ai_question_required")
        self.assertEqual(operator_ignored.reason, "ai_question_required")
        self.assertEqual((remote_question.route, operator_question.route), ("ai", "ai"))
        self.assertEqual([request.messages[-1].content for request in fake.requests], ["对方问题", "本人问题"])
        self.assertEqual([request.text for request in sender.requests], ["AI 回复", "AI 回复"])

    def test_keyword_has_priority_over_ai(self):
        runtime, fake, sender = make_runtime(self, keywords=(KeywordRule("ping", "pong", "exact"),))
        result = runtime.handle(make_message("m1", ConversationKey("personal", "p"), "ping"))
        self.assertEqual(result.route, "keyword")
        self.assertEqual(result.replies, ("pong",))
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, "pong")

    def test_policy_allowlist_and_group_question_prefix(self):
        options = {"personal_allowlist": (AllowlistEntry("p"),), "group_allowlist": (AllowlistEntry("g"),)}
        runtime, fake, _sender = make_runtime(self, **options)
        group = ConversationKey("group", "g")
        self.assertEqual(runtime.handle(make_message("a", group, "问题", sender="u1")).status, "ignored")
        self.assertEqual(runtime.handle(make_message("b", ConversationKey("group", "other"), "问题", sender="u1", mentioned=True)).status, "ignored")
        self.assertEqual(runtime.handle(make_message("c", group, "问 问题", sender="u1")).status, "completed")

    def test_allowlisted_group_custom_keyword_bypasses_mention(self):
        runtime, fake, sender = make_runtime(
            self,
            keywords=(KeywordRule("内部口令", "固定回复", "exact"),),
        )
        result = runtime.handle(make_message("keyword-group", ConversationKey("group", "g"), "内部口令"))
        self.assertEqual(result.route, "keyword")
        self.assertEqual(result.replies, ("固定回复",))
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, "固定回复")

    def test_allowlisted_remote_message_is_mirrored_to_bot_personal_conversation(self):
        key = ConversationKey("personal", "p")
        mirror = ConversationKey("personal", "bot")
        runtime, fake, sender = make_runtime(self, mirror_conversation=mirror)
        message = make_message("mirror-personal", key, "问 你今天有空吗？", sender="u1")
        result = runtime.handle(message)
        timestamp = message.sent_at.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(
            [(request.conversation, request.text) for request in sender.requests],
            [
                (mirror, f"EHOMEBOT 消息同步：u1于{timestamp}（北京时间）发来消息：问 你今天有空吗？"),
                (key, "AI 回复"),
            ],
        )

    def test_allowlisted_group_message_is_mirrored_without_triggering_ai_when_not_a_question(self):
        key = ConversationKey("group", "g")
        mirror = ConversationKey("personal", "bot")
        runtime, fake, sender = make_runtime(self, mirror_conversation=mirror)
        result = runtime.handle(make_message("mirror-group", key, "群里通知", sender="u1"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "ai_question_required")
        self.assertEqual(fake.requests, [])
        self.assertEqual(len(sender.requests), 1)
        self.assertEqual(sender.requests[0].conversation, mirror)
        self.assertIn("群聊g中，u1于", sender.requests[0].text)
        self.assertIn("发来消息：群里通知", sender.requests[0].text)

    def test_allowlisted_group_question_is_mirrored_and_replied_to_in_group_without_mention(self):
        key = ConversationKey("group", "g")
        mirror = ConversationKey("personal", "bot")
        runtime, fake, sender = make_runtime(self, mirror_conversation=mirror)
        result = runtime.handle(make_message("mirror-group-question", key, "问 请回复", sender="u1"))
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(fake.requests[0].messages[-1].content, "请回复")
        self.assertEqual([request.conversation for request in sender.requests], [mirror, key])
        self.assertIn("发来消息：问 请回复", sender.requests[0].text)
        self.assertEqual(sender.requests[1].text, "AI 回复")

    def test_unallowlisted_message_is_not_mirrored_and_duplicate_is_not_replayed(self):
        key = ConversationKey("personal", "not-whitelisted")
        mirror = ConversationKey("personal", "bot")
        runtime, fake, sender = make_runtime(self, mirror_conversation=mirror)
        first = runtime.handle(make_message("mirror-denied", key, "不会同步", sender="u1"))
        duplicate = runtime.handle(make_message("mirror-denied", key, "不会同步", sender="u1"))
        self.assertEqual(first.reason, "not_whitelisted")
        self.assertEqual(duplicate.status, "duplicate")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_bot_account_command_cannot_bypass_session_allowlist(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("personal", "not-whitelisted")
        result = runtime.handle(make_message("bot-command-outside", key, "菜单", sender="bot", origin="operator"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "not_whitelisted")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_operator_plain_text_is_observed_without_triggering_ai(self):
        runtime, fake, sender = make_runtime(self)
        result = runtime.handle(make_message("operator-plain", ConversationKey("personal", "p"), "普通聊天", origin="operator"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "ai_question_required")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_fixed_commands_use_exact_chinese_words(self):
        runtime, fake, sender = make_runtime(self)
        key = ConversationKey("personal", "p")
        help_result = runtime.handle(make_message("help", key, "菜单", origin="operator"))
        status_result = runtime.handle(make_message("status", key, "状态", origin="operator"))
        clear_result = runtime.handle(make_message("clear", key, "清空", origin="operator"))
        self.assertEqual((help_result.route, status_result.route, clear_result.route), ("command", "command", "command"))
        self.assertEqual(help_result.replies, (
            "欢迎使用EHOMEBOT！查看BOT所有功能：菜单\n\n"
            "AI功能：\n"
            "AI对话：问+空格+问题（问 XXX）；查看运行状态：状态；停止当前回复：停止；清空上下文：清空\n\n"
            "万能查询：\n"
            "查 飞行经历 姓名 YYYY/MM/DD-YYYY/MM/DD；\n"
            "年度统计 姓名 YYYY；\n"
            "飞了多少班 姓名 YYYY、YYYY/M 或 YYYY/M-YYYY/M；\n"
            "查 背景 姓名；\n"
            "查 技术等级 姓名；\n"
            "查 运行资格 姓名；\n"
            "查 资质 资格代码（如 RAMA）；\n"
            "查 资质 CAP（全部机长/教员名单）；\n"
            "查 资质 FO（全部副驾驶名单）；\n"
            "查 资质 A+B-C（+并集，-差集，结果去重）；\n"
            "查 CAAC 注册人员；\n"
            "查 CAAC 语言 姓名（执照备注）；\n"
            "查 CAAC 机长航线 姓名；\n"
            "查 CAAC 应急；\n"
            "查 我的OA；\n"
            "OA 已阅X条；\n"
            "OA 全部已阅；\n"
            "锁班（查看可用类型）；\n"
            "锁班 姓名 锁班类型 YYYY/MM/DD-YYYY/MM/DD [备注内容]；\n"
            "统计 航线检查\n\n"
            "历史功能：\n"
            "总结 X天；总结 全部；龙王统计；潜水统计",
        ))
        self.assertIn("模型服务：可用", status_result.replies[0])
        self.assertNotIn("当前模型", status_result.replies[0])
        self.assertNotIn("fake", status_result.replies[0])
        self.assertEqual(clear_result.replies, ("已清空当前会话上下文。",))
        self.assertEqual(fake.requests, [])
        self.assertEqual(len(sender.requests), 3)

    def test_retired_slash_commands_and_invalid_summary_syntax_are_rejected(self):
        runtime, fake, sender = make_runtime(self, keywords=(KeywordRule("/help", "旧关键词旁路", "exact"),))
        key = ConversationKey("personal", "p")
        values = (
            "/help", "/status", "/stop", "/clear",
            "/ help", "/ status", "/ stop", "/ clear",
            "/总结 3天", "总结3天", "定时任务 明天提醒我", "/\thelp",
        )
        for index, text in enumerate(values):
            origin = "remote" if index == 0 else "operator"
            result = runtime.handle(make_message(f"legacy-{index}", key, text, origin=origin))
            self.assertEqual(result.status, "ignored")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_retired_schedule_command_is_ordinary_operator_message(self):
        runtime, fake, sender = make_runtime(self)
        result = runtime.handle(make_message("work-empty", ConversationKey("personal", "p"), "定时任务", origin="operator"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "ai_question_required")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_ai_switch_does_not_disable_fixed_commands_or_universal_query(self):
        class QueryClient:
            def __init__(self):
                self.sessions = []
                self.calls = []

            def require_session(self, system_id):
                self.sessions.append(system_id)

            def execute(self, operation, parameters):
                self.calls.append((operation, dict(parameters)))
                return UniversalQueryResult(
                    operation,
                    {"ok": True, "state": "completed", "operation": operation,
                     "result": {"summary": {"total": 3}, "tables": []}},
                )

        client = QueryClient()
        runtime, fake, sender = make_runtime(
            self,
            ai_enabled=False,
            universal_query_client=client,
        )
        key = ConversationKey("personal", "p")
        menu = runtime.handle(make_message("ai-off-menu", key, "菜单"))
        status = runtime.handle(make_message("ai-off-status", key, "状态"))
        query = runtime.handle(make_message("ai-off-query", key, "查 CAAC 注册人员"))

        self.assertEqual(menu.status, "completed")
        self.assertIn("万能查询：", menu.replies[0])
        self.assertEqual(status.replies[0].splitlines()[2], "AI功能：已关闭")
        self.assertEqual(query.replies, ("3",))
        self.assertEqual(client.sessions, ["caac-fsop"])
        self.assertEqual(fake.requests, [])

if __name__ == "__main__":
    unittest.main()
