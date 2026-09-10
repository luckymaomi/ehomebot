import unittest
from datetime import timedelta, timezone

from tests.support.runtime_fakes import (
    AllowlistEntry,
    ConversationKey,
    EntertainmentRegistry,
    FailingContentProvider,
    FakeAIProvider,
    FakeContentProvider,
    KeywordRule,
    ParameterizedContentProvider,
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

        self.assertEqual(remote_ignored.reason, "personal_question_required")
        self.assertEqual(operator_ignored.reason, "personal_question_required")
        self.assertEqual((remote_question.route, operator_question.route), ("ai", "ai"))
        self.assertEqual([request.messages[-1].content for request in fake.requests], ["对方问题", "本人问题"])
        self.assertEqual([request.text for request in sender.requests], ["AI 回复", "AI 回复"])

    def test_group_ai_requires_mention_for_remote_and_operator_messages_without_question_prefix(self):
        runtime, fake, sender = make_runtime(self, bot_name="EhomeBot")
        key = ConversationKey("group", "g")

        remote_ignored = runtime.handle(make_message("group-remote-plain", key, "群消息"))
        operator_ignored = runtime.handle(make_message("group-operator-plain", key, "群消息", origin="operator"))
        remote_mention = runtime.handle(make_message("group-remote-mention", key, "@EhomeBot 对方问题", mentioned=True))
        operator_mention = runtime.handle(make_message("group-operator-mention", key, "@EhomeBot 本人问题", origin="operator", mentioned=True))

        self.assertEqual(remote_ignored.reason, "mention_required")
        self.assertEqual(operator_ignored.reason, "mention_required")
        self.assertEqual((remote_mention.route, operator_mention.route), ("ai", "ai"))
        self.assertEqual([request.messages[-1].content for request in fake.requests], ["对方问题", "本人问题"])
        self.assertEqual([request.text for request in sender.requests], ["AI 回复", "AI 回复"])

    def test_entertainment_can_be_disabled_without_provider_or_ai(self):
        diary = FakeContentProvider("不应返回")
        runtime, fake, sender = make_runtime(
            self,
            entertainment=EntertainmentRegistry.default({"love_diary": diary}),
            runtime_options={"entertainment_enabled": False},
        )

        result = runtime.handle(make_message("entertainment-disabled", ConversationKey("personal", "p"), "舔狗日记"))

        self.assertEqual(result.route, "love_diary")
        self.assertEqual(result.replies, ("娱乐功能已关闭。",))
        self.assertEqual(diary.calls, 0)
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, "娱乐功能已关闭。")

    def test_keyword_has_priority_over_ai(self):
        runtime, fake, sender = make_runtime(self, keywords=(KeywordRule("ping", "pong", "exact"),))
        result = runtime.handle(make_message("m1", ConversationKey("personal", "p"), "ping"))
        self.assertEqual(result.route, "keyword")
        self.assertEqual(result.replies, ("pong",))
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, "pong")

    def test_love_diary_keyword_uses_its_provider_before_ai(self):
        phrase = FakeContentProvider("来自服务的情话")
        runtime, fake, sender = make_runtime(self, entertainment=EntertainmentRegistry.default({"love_diary": phrase}))
        result = runtime.handle(make_message("love", ConversationKey("personal", "p"), "舔狗日记"))
        self.assertEqual(result.route, "love_diary")
        self.assertEqual(result.replies, ("来自服务的情话",))
        self.assertEqual(phrase.calls, 1)
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, "来自服务的情话")

    def test_policy_allowlist_and_group_mention(self):
        options = {"personal_allowlist": (AllowlistEntry("p"),), "group_allowlist": (AllowlistEntry("g"),)}
        runtime, fake, _sender = make_runtime(self, **options)
        group = ConversationKey("group", "g")
        self.assertEqual(runtime.handle(make_message("a", group, "问题", sender="u1")).status, "ignored")
        self.assertEqual(runtime.handle(make_message("b", ConversationKey("group", "other"), "问题", sender="u1", mentioned=True)).status, "ignored")
        self.assertEqual(runtime.handle(make_message("c", group, "问题", sender="u1", mentioned=True)).status, "completed")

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

    def test_allowlisted_group_message_is_mirrored_without_triggering_ai_when_not_mentioned(self):
        key = ConversationKey("group", "g")
        mirror = ConversationKey("personal", "bot")
        runtime, fake, sender = make_runtime(self, mirror_conversation=mirror)
        result = runtime.handle(make_message("mirror-group", key, "群里通知", sender="u1"))
        self.assertEqual(result.status, "ignored")
        self.assertEqual(result.reason, "mention_required")
        self.assertEqual(fake.requests, [])
        self.assertEqual(len(sender.requests), 1)
        self.assertEqual(sender.requests[0].conversation, mirror)
        self.assertIn("群聊g中，u1于", sender.requests[0].text)
        self.assertIn("发来消息：群里通知", sender.requests[0].text)

    def test_allowlisted_group_mention_is_mirrored_and_replied_to_in_group(self):
        key = ConversationKey("group", "g")
        mirror = ConversationKey("personal", "bot")
        runtime, fake, sender = make_runtime(self, mirror_conversation=mirror, bot_name="EhomeBot")
        result = runtime.handle(make_message("mirror-group-mention", key, "@EhomeBot 请回复", sender="u1", mentioned=True))
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(fake.requests[0].messages[-1].content, "请回复")
        self.assertEqual([request.conversation for request in sender.requests], [mirror, key])
        self.assertIn("发来消息：@EhomeBot 请回复", sender.requests[0].text)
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

    def test_bot_account_can_trigger_deterministic_commands_in_allowlisted_session(self):
        phrase = FakeContentProvider("自己触发的情话")
        runtime, fake, sender = make_runtime(self, entertainment=EntertainmentRegistry.default({"love_diary": phrase}))
        key = ConversationKey("personal", "p")
        result = runtime.handle(make_message("bot-command", key, "舔狗日记", sender="bot", origin="operator"))
        ignored = runtime.handle(make_message("bot-reply", key, "自己触发的情话", sender="bot", origin="automation"))
        self.assertEqual(result.route, "love_diary")
        self.assertEqual(ignored.status, "ignored")
        self.assertEqual(fake.requests, [])
        self.assertEqual([item.text for item in sender.requests], ["自己触发的情话"])

    def test_entertainment_keywords_use_independent_providers(self):
        countdown = FakeContentProvider("教师节 5天")
        kfc = FakeContentProvider("疯狂星期四文案")
        food = FakeContentProvider("今天吃水果")
        registry = EntertainmentRegistry.default({"countdown_day": countdown, "kfc_thursday": kfc, "food": food})
        runtime, fake, sender = make_runtime(self, entertainment=registry)
        countdown_result = runtime.handle(make_message("countdown", ConversationKey("personal", "p"), "倒数日"))
        kfc_result = runtime.handle(make_message("kfc", ConversationKey("personal", "p"), "疯狂星期四"))
        food_result = runtime.handle(make_message("food", ConversationKey("personal", "p"), "吃什么"))
        self.assertEqual(countdown_result.route, "countdown_day")
        self.assertEqual(kfc_result.route, "kfc_thursday")
        self.assertEqual(food_result.route, "food")
        self.assertEqual([countdown.calls, kfc.calls, food.calls], [1, 1, 1])
        self.assertEqual([item.text for item in sender.requests], ["教师节 5天", "疯狂星期四文案", "今天吃水果"])
        self.assertEqual(fake.requests, [])

    def test_entertainment_aliases_share_their_feature_provider(self):
        love_diary = FakeContentProvider("舔狗日记内容")
        kfc = FakeContentProvider("疯狂星期四文案")
        food = FakeContentProvider("今天吃水果")
        registry = EntertainmentRegistry.default({"love_diary": love_diary, "kfc_thursday": kfc, "food": food})
        runtime, fake, sender = make_runtime(self, entertainment=registry)
        cases = (
            ("舔狗日记", "love_diary"),
            ("舔狗", "love_diary"),
            ("舔我", "love_diary"),
            ("疯狂星期四", "kfc_thursday"),
            ("疯狂星期4", "kfc_thursday"),
            ("肯德基", "kfc_thursday"),
            ("KFC", "kfc_thursday"),
            ("吃什么", "food"),
        )
        for index, (keyword, route) in enumerate(cases):
            with self.subTest(keyword=keyword):
                result = runtime.handle(
                    make_message(f"entertainment-{index}", ConversationKey("personal", "p"), keyword)
                )
                self.assertEqual(result.route, route)

        self.assertEqual((love_diary.calls, kfc.calls, food.calls), (3, 4, 1))
        self.assertEqual(len(sender.requests), len(cases))
        self.assertEqual(fake.requests, [])

    def test_entertainment_service_failure_returns_a_friendly_reply_without_ai(self):
        countdown = FailingContentProvider("倒数日服务暂时不可用，请稍后再试。")
        registry = EntertainmentRegistry.default({"countdown_day": countdown})
        runtime, fake, sender = make_runtime(self, entertainment=registry)
        result = runtime.handle(make_message("countdown-failed", ConversationKey("personal", "p"), "倒数日"))
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.route, "countdown_day")
        self.assertEqual(result.replies, ("倒数日服务暂时不可用，发送“菜单”查看所有功能。",))
        self.assertEqual(countdown.calls, 1)
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests[0].text, result.replies[0])

    def test_entertainment_keywords_require_an_exact_match(self):
        countdown = FakeContentProvider("教师节 5天")
        registry = EntertainmentRegistry.default({"countdown_day": countdown})
        runtime, fake, _sender = make_runtime(self, entertainment=registry)
        result = runtime.handle(make_message("countdown-question", ConversationKey("personal", "p"), "问 请告诉我倒数日"))
        self.assertEqual(result.route, "ai")
        self.assertEqual(countdown.calls, 0)
        self.assertEqual(len(fake.requests), 1)

    def test_parameterized_entertainment_commands_use_the_registered_provider(self):
        hot = ParameterizedContentProvider("热榜结果")
        fortune = ParameterizedContentProvider("运势结果")
        registry = EntertainmentRegistry.default({"daily_hot": hot, "fortune": fortune})
        runtime, fake, sender = make_runtime(self, entertainment=registry)
        key = ConversationKey("personal", "p")

        hot_result = runtime.handle(make_message("hot", key, "热榜 微博"))
        fortune_result = runtime.handle(make_message("fortune", key, "运势 白羊"))

        self.assertEqual(hot_result.route, "daily_hot")
        self.assertEqual(fortune_result.route, "fortune")
        self.assertEqual((hot.arguments, fortune.arguments), (["微博"], ["白羊"]))
        self.assertEqual([item.text for item in sender.requests], ["热榜结果：微博", "运势结果：白羊"])
        self.assertEqual(fake.requests, [])

    def test_parameterized_entertainment_commands_without_argument_list_options(self):
        hot = ParameterizedContentProvider("可用热榜平台")
        fortune = ParameterizedContentProvider("可查询星座")
        registry = EntertainmentRegistry.default({"daily_hot": hot, "fortune": fortune})
        runtime, fake, sender = make_runtime(self, entertainment=registry)
        key = ConversationKey("personal", "p")

        hot_result = runtime.handle(make_message("hot-options", key, "热榜"))
        fortune_result = runtime.handle(make_message("fortune-options", key, "运势"))

        self.assertEqual((hot_result.route, fortune_result.route), ("daily_hot", "fortune"))
        self.assertEqual((hot.arguments, fortune.arguments), ([], []))
        self.assertEqual([item.text for item in sender.requests], ["可用热榜平台", "可查询星座"])
        self.assertEqual(fake.requests, [])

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
        self.assertEqual(result.reason, "personal_question_required")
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
            "AI对话：私聊问+空格+问题（问 XXX）；群聊@机器人+空格+问题；查看运行状态：状态；停止当前回复：停止；清空上下文：清空\n\n"
            "万能查询：\n"
            "查 飞行经历 姓名 YYYY/MM/DD-YYYY/MM/DD；查 背景 姓名；查 技术等级 姓名；查 运行资格 姓名；查 资质 资格代码（如 RAMA）；查 资质 CAP（全部机长/教员名单）；查 资质 FO（全部副驾驶名单）；查 资质 A+B-C（+并集，-差集，结果去重）；查 CAAC 注册人员；查 CAAC 语言 姓名（执照备注）；查 CAAC 机长航线 姓名；锁班（查看可用类型）；锁班 姓名 锁班类型 YYYY/MM/DD-YYYY/MM/DD [备注内容]\n\n"
            "历史功能：\n"
            "总结 X天；总结 全部；龙王统计；潜水统计\n\n"
            "娱乐功能：\n"
            "关键词：舔狗日记、舔狗、舔我；倒数日；疯狂星期四、疯狂星期4、肯德基、KFC、kfc；吃什么；今日新闻；历史上的今天；热榜；热榜 平台名；运势；运势 星座；",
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
        self.assertEqual(result.reason, "personal_question_required")
        self.assertEqual(fake.requests, [])
        self.assertEqual(sender.requests, [])

    def test_ai_switch_does_not_disable_fixed_commands_or_independent_features(self):
        diary = FakeContentProvider("独立娱乐结果")
        registry = EntertainmentRegistry.default({"love_diary": diary})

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
            entertainment=registry,
            universal_query_client=client,
        )
        key = ConversationKey("personal", "p")
        menu = runtime.handle(make_message("ai-off-menu", key, "菜单"))
        status = runtime.handle(make_message("ai-off-status", key, "状态"))
        query = runtime.handle(make_message("ai-off-query", key, "查 CAAC 注册人员"))
        entertainment = runtime.handle(make_message("ai-off-entertainment", key, "舔狗日记"))

        self.assertEqual(menu.status, "completed")
        self.assertIn("万能查询：", menu.replies[0])
        self.assertEqual(status.replies[0].splitlines()[2], "AI功能：已关闭")
        self.assertEqual(query.replies, ("3",))
        self.assertEqual(entertainment.replies, ("独立娱乐结果",))
        self.assertEqual(client.sessions, ["caac-fsop"])
        self.assertEqual(diary.calls, 1)
        self.assertEqual(fake.requests, [])

if __name__ == "__main__":
    unittest.main()
