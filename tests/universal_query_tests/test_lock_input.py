from __future__ import annotations

from dataclasses import replace
from datetime import date
from itertools import permutations, product
import time
import unittest

from tests.universal_query_tests.test_universal_query import FakeUniversalClient, make_roster
from tests.support.runtime_factory import make_message, make_runtime
from core.contracts import ConversationKey
from universal_query.client import UniversalQueryError
from universal_query.lock_dates import extract_lock_dates
from universal_query.service import UniversalQueryService


def lock_client():
    client = FakeUniversalClient()
    client.lock_options = [
        {"value": "ALV_FD", "label": "飞行员公休（订座）"},
        {"value": "RECU_LVE", "label": "健康疗养"},
        {"value": "CHILD_LVE", "label": "育儿假"},
        {"value": "MAT_FA_LVE", "label": "陪产假"},
        {"value": "GROUND_REST", "label": "地面休息"},
    ]
    return client


class LockInputTests(unittest.TestCase):
    def test_all_field_orders_produce_the_same_preview(self):
        client = lock_client()
        service = UniversalQueryService(client, make_roster(self))
        for (label, code), separator in product(
            (("公休", "ALV_FD"), ("疗养假", "RECU_LVE"), ("育儿", "CHILD_LVE"),
             ("陪产假", "MAT_FA_LVE"), ("地面休息", "GROUND_REST")),
            ("", " ", "。", "，", "；", "\n"),
        ):
            for fields in permutations(("测试甲", label, "12/7-12/9")):
                text = "锁班" + separator.join(fields)
                with self.subTest(text=text):
                    request = service.execute(text, today=date(2026, 12, 8)).prepared_lock
                    self.assertEqual((request.staff_name, request.staff_number), ("测试甲", "298838"))
                    self.assertEqual((request.lock_code, request.start_date, request.end_date, request.remark),
                                     (code, "2026-12-07", "2026-12-09", ""))
        self.assertEqual(client.calls, [])

    def test_polite_phrases_labels_and_punctuation_are_cleaned(self):
        service = UniversalQueryService(lock_client(), make_roster(self))
        cases = (
            "锁班测试甲12/7-12/9。公休",
            "请帮我锁一下测试甲，12月7日至9日安排公休，谢谢",
            "麻烦帮我锁班，公休给测试甲，从12.7到12.9，谢谢啦",
            "锁姓名：测试甲；日期：12/7-9；类型：公休。",
            "锁班类型：公休，人员：测试甲，起止日期：12/7-12/9",
            "锁：日期范围：12/7-12/9，类型：公休，姓名：测试甲",
            "锁班测试甲（12.7～12.9）公休",
            "锁 测试甲 公 休 １２／７－１２／９",
            "锁 公休 12/7-9 测 试 甲",
            "锁 测试甲 公休（飞行员公休订座）12/7-12/9",
            "帮我锁个公休给测试甲12/7-9",
            "请帮我给测试甲锁公休12/7-12/9",
            "麻烦帮我把测试甲12/7-12/9锁成公休",
            "请锁班测试甲，12/7-12/9，这几天安排成公休就行",
        )
        for text in cases:
            with self.subTest(text=text):
                request = service.execute(text, today=date(2026, 12, 8)).prepared_lock
                self.assertEqual((request.lock_code, request.start_date, request.end_date, request.remark),
                                 ("ALV_FD", "2026-12-07", "2026-12-09", ""))

    def test_marked_remarks_can_precede_labelled_fields_and_keep_their_contents(self):
        service = UniversalQueryService(lock_client(), make_roster(self))
        note = "测试乙12/20育儿接送，保留原文。"
        cases = (
            f"锁班测试甲12/7-12/9。公休 备注：{note}",
            f"锁备注：{note}；姓名：测试甲；日期：12/7-12/9；类型：公休",
            f"锁日期：12/7-12/9；原因：{note}；类型：公休；人员：测试甲",
            f"锁备注：{note}\n姓名：测试甲\n日期：12/7-9\n类型：公休",
        )
        for text in cases:
            with self.subTest(text=text):
                request = service.execute(text, today=date(2026, 12, 8)).prepared_lock
                self.assertEqual((request.staff_name, request.lock_code), ("测试甲", "ALV_FD"))
                self.assertEqual(request.remark, note)

        multiline_note = "第一行说明\n第二行说明，保留  两个空格。"
        request = service.execute(
            f"锁测试甲12/7-9公休备注：{multiline_note}", today=date(2026, 12, 8),
        ).prepared_lock
        self.assertEqual(request.remark, multiline_note)

    def test_current_cloud_type_names_and_codes_work_in_unordered_input(self):
        client = lock_client()
        client.lock_options.append({"value": "LOCAL_COURSE", "label": "本场课程"})
        service = UniversalQueryService(client, make_roster(self))
        for label in ("本场课程", "LOCAL_COURSE", "LOCAL_COURSE-本场课程"):
            with self.subTest(label=label):
                request = service.execute(f"锁12/7-9。{label} 测试甲", today=date(2026, 12, 8)).prepared_lock
                self.assertEqual(request.lock_code, "LOCAL_COURSE")
        request = service.execute("锁测试甲12/7-9 LOCAL_COURSE recurrent", today=date(2026, 12, 8)).prepared_lock
        self.assertEqual((request.lock_code, request.remark), ("LOCAL_COURSE", "recurrent"))

    def test_conflicting_types_return_a_clarification_without_submitting(self):
        client = lock_client()
        runtime, _, _ = make_runtime(self, universal_query_client=client, crew_roster=make_roster(self))
        response = runtime.handle(make_message("conflict", ConversationKey("personal", "p"),
                                             "锁测试甲公休12/7-12/9育儿"))
        self.assertIn("多个不同的锁班类型", response.replies[0])
        self.assertEqual(client.calls, [])

    def test_spoken_commands_produce_complete_previews_without_writing(self):
        client = lock_client()
        service = UniversalQueryService(client, make_roster(self))
        cases = (
            ("锁测试甲公休12/7-12/9", "ALV_FD", "2026-12-07", "2026-12-09"),
            ("锁班/测试甲 公休假12.1-12.2", "ALV_FD", "2026-12-01", "2026-12-02"),
            ("锁 测试甲 飞行员公休订座12月7日到12.8", "ALV_FD", "2026-12-07", "2026-12-08"),
            ("锁班 测试甲 年假（公休假） 12月7日至9日", "ALV_FD", "2026-12-07", "2026-12-09"),
            ("锁 测试甲 ALV-年假（公休假） 12/7-9", "ALV_FD", "2026-12-07", "2026-12-09"),
            ("锁 测试甲 育儿 12/7-9", "CHILD_LVE", "2026-12-07", "2026-12-09"),
            ("锁班 测试甲 12/7-12/9育儿假", "CHILD_LVE", "2026-12-07", "2026-12-09"),
            ("锁 测试甲 疗养12.7-12.9", "RECU_LVE", "2026-12-07", "2026-12-09"),
            ("锁班 测试甲 疗养假 2027.1.1-2027.1.2", "RECU_LVE", "2027-01-01", "2027-01-02"),
            ("锁 测试甲 健康疗养 2026年12月31日到2027年1月2日", "RECU_LVE", "2026-12-31", "2027-01-02"),
            ("锁班测试甲健康疗养假12月7日", "RECU_LVE", "2026-12-07", "2026-12-07"),
            ("锁班 测试甲 陪产 １２／７－１２／９", "MAT_FA_LVE", "2026-12-07", "2026-12-09"),
        )
        for text, code, start, end in cases:
            with self.subTest(text=text):
                execution = service.execute(text, today=date(2026, 12, 8))
                request = execution.prepared_lock
                self.assertEqual((request.staff_name, request.staff_number), ("测试甲", "298838"))
                self.assertEqual((request.lock_code, request.start_date, request.end_date), (code, start, end))
                self.assertIn("回复“确认”执行", execution.replies[0])
                self.assertIn(start, execution.replies[0])
                self.assertIn(request.lock_label, execution.replies[0])
        self.assertEqual(client.calls, [])

    def test_remarks_and_omitted_year_are_frozen_in_preview(self):
        service = UniversalQueryService(lock_client(), make_roster(self))
        execution = service.execute("锁 给测试甲 公休 12/7-12/9 备注：家庭安排", today=date(2028, 1, 1))
        self.assertEqual(execution.prepared_lock.start_date, "2028-12-07")
        self.assertEqual(execution.prepared_lock.remark, "家庭安排")
        self.assertIn("备注：家庭安排", execution.replies[0])

    def test_calendar_input_that_needs_clarification_is_reported(self):
        for text in ("2/30-3/1", "12/31-1/2", "12/7-", "12/7-12/9 12/11-12/12"):
            with self.subTest(text=text), self.assertRaises(UniversalQueryError):
                extract_lock_dates(text, today=date(2026, 12, 8))

    def test_remote_actor_confirms_exact_preview_once_with_ai_disabled(self):
        client = lock_client()
        runtime, provider, _ = make_runtime(self, universal_query_client=client, crew_roster=make_roster(self), ai_enabled=False)
        key = ConversationKey("personal", "p")
        preview = runtime.handle(make_message("prepare", key, "锁12/7-12/9测试甲。公休备注：家庭安排"))
        self.assertIn("请核对锁班信息", preview.replies[0])
        self.assertEqual(client.calls, [])
        result = runtime.handle(make_message("confirm", key, "确认"))
        self.assertIn("锁班成功", result.replies[0])
        self.assertEqual([call[0] for call in client.calls], ["lock-entry.submit", "lock-entry.approve-pending"])
        self.assertEqual(client.calls[0][1]["lockType"], "ALV_FD")
        self.assertEqual(client.calls[0][1]["lockRemark"], "家庭安排")
        runtime.handle(make_message("confirm-again", key, "确认"))
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(provider.requests, [])

    def test_group_previews_belong_to_each_actor_and_conversation(self):
        client = lock_client()
        runtime, _, _ = make_runtime(self, universal_query_client=client, crew_roster=make_roster(self))
        group, personal = ConversationKey("group", "g"), ConversationKey("personal", "p")
        runtime.handle(make_message("a", group, "锁测试甲公休12/7-12/9", sender="actor-a"))
        runtime.handle(make_message("b", group, "锁测试乙育儿12/7-12/9", sender="actor-b"))
        runtime.handle(make_message("c", personal, "锁测试甲疗养12/7-12/9", sender="actor-a"))
        for index, (key, actor) in enumerate(((group, "actor-b"), (personal, "actor-a"), (group, "actor-a"))):
            runtime.handle(make_message(f"confirmation-{index}", key, "确认", sender=actor))
        self.assertEqual([(parameters["staffnum"], parameters["lockType"]) for operation, parameters in client.calls if operation == "lock-entry.submit"], [
            ("298839", "CHILD_LVE"), ("298838", "RECU_LVE"), ("298838", "ALV_FD"),
        ])

    def test_cancel_then_replace_preview_executes_only_latest_request(self):
        client = lock_client()
        runtime, _, _ = make_runtime(self, universal_query_client=client, crew_roster=make_roster(self))
        key = ConversationKey("personal", "p")
        runtime.handle(make_message("first", key, "锁测试甲公休12/7-12/9"))
        cancelled = runtime.handle(make_message("cancel", key, "取消"))
        self.assertEqual(cancelled.replies, ("已取消本次锁班。",))
        runtime.handle(make_message("second", key, "锁测试甲育儿12/7-12/9"))
        runtime.handle(make_message("third", key, "锁测试甲疗养12/7-12/9"))
        runtime.handle(make_message("confirm", key, "确认"))
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(client.calls[0][1]["lockType"], "RECU_LVE")

    def test_confirmation_reports_expired_preview(self):
        client = lock_client()
        runtime, _, _ = make_runtime(self, universal_query_client=client, crew_roster=make_roster(self))
        key = ConversationKey("personal", "p")
        runtime.handle(make_message("request", key, "锁测试甲公休12/7-12/9"))
        conversation = runtime.conversations.get(key)
        conversation.pending_locks["u1"] = replace(conversation.pending_locks["u1"], expires_at=time.monotonic() - 1)
        result = runtime.handle(make_message("confirm", key, "确认"))
        self.assertIn("预览已过期", result.replies[0])
        self.assertEqual(client.calls, [])
