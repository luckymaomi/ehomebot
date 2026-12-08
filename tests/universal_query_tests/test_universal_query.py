from __future__ import annotations

import sys
import tempfile
import json
from datetime import date
import unittest
from pathlib import Path
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from universal_query.client import UniversalQueryClient, UniversalQueryError
from universal_query.contracts import UniversalQueryResult
from universal_query.formatter import (
    format_lock_approval_result,
    format_lock_result,
    format_result,
    lock_result_remark,
    lock_submission_state,
)
from universal_query.parser import UniversalQueryParser
from universal_query.roster import CrewRoster, CrewRosterError, sync_crew_roster
from universal_query.service import UniversalQueryService

from support.runtime_factory import make_message, make_runtime
from core.contracts import ConversationKey


def result(operation: str, *, summary=None, tables=None):
    return UniversalQueryResult(
        operation,
        {
            "ok": True,
            "state": "completed",
            "operation": operation,
            "result": {"summary": summary or {}, "tables": tables or []},
        },
    )


def make_roster(testcase):
    temporary = tempfile.TemporaryDirectory()
    testcase.addCleanup(temporary.cleanup)
    path = Path(temporary.name) / "roster.json"
    path.write_text(json.dumps({"schema_version": 1, "entries": [
        {"staff_number": "298838", "name": "测试甲"},
        {"staff_number": "298839", "name": "测试乙"},
    ]}, ensure_ascii=False), encoding="utf-8")
    return CrewRoster(path)


class FakeUniversalClient:
    def __init__(self):
        self.calls = []
        self.option_calls = []
        self.session_calls = []
        self.lock_options = [
            {"value": "GROUND_REST", "label": "地面休息", "displayLabel": "地面休息", "dateSplitFlag": "0"},
        ]
        self.approval_error = ""

    def require_session(self, system_id):
        self.session_calls.append(system_id)

    def options(self, source):
        self.option_calls.append(source)
        return self.lock_options

    def execute(self, operation, parameters):
        self.calls.append((operation, dict(parameters)))
        if operation == "lock-entry.submit":
            remark = parameters.get("lockRemark") or "测试操作员:地面休息"
            return result(operation, summary={
                "outcome": "提交成功",
                "lockStatuses": ["待审批"],
                "remark": remark,
            }, tables=[
                {"id": "results", "title": "普通结果", "rows": [{"锁班状态": "待审批"}]},
            ])
        if operation == "lock-entry.approve-pending":
            if self.approval_error:
                raise UniversalQueryError(self.approval_error)
            return result(operation, summary={
                "outcome": "通过成功",
                "lockStatuses": ["已锁"],
                "remark": parameters.get("lockRemark") or "测试操作员:地面休息",
            }, tables=[
                {"id": "results", "title": "通过结果", "rows": [{"状态": "已锁"}]},
            ])
        return result(operation, summary={"total": 2}, tables=[
            {"id": "one", "title": "结果表", "rows": [{"姓名": "测试甲", "员工号": "298838"}]},
            {"id": "two", "title": "第二张表", "rows": [{"字段": "值"}]},
        ])


class UniversalQueryTests(unittest.TestCase):
    def test_parser_normalizes_dates_and_lock_fields(self):
        service = UniversalQueryService(FakeUniversalClient(), make_roster(self))
        lock = service.execute("锁班 测试甲 地面休息 2026/11/1-2026/11/1 备注测试").prepared_lock
        self.assertEqual(lock.staff_name, "测试甲")
        self.assertEqual(lock.lock_label, "地面休息")
        self.assertEqual(lock.start_date, "2026-11-01")
        self.assertEqual(lock.remark, "备注测试")
        default = service.execute("锁班 测试甲 地面休息 2026/11/1-2026/11/1").prepared_lock
        self.assertEqual(default.remark, "")

    def test_parser_accepts_oa_commands(self):
        count = UniversalQueryParser.parse("查 我的OA")
        read = UniversalQueryParser.parse("OA 已阅5条")
        all_read = UniversalQueryParser.parse("OA 全部已阅")
        self.assertEqual(count.kind, "oa_count")
        self.assertEqual(read.parameters, {"count": 5})
        self.assertEqual(all_read.parameters, {"count": 999999})

    def test_oa_formatter_projects_unread_and_read_summary(self):
        unread = format_result(
            "oa_count",
            result("oa-read.count", summary={"total": 13, "eligible": 9, "skipped": 4}),
            account_name="张峻哲",
        )
        read = format_result("oa_read", result("oa-read.read", summary={"readCount": 5, "remaining": 4}))
        workflow_read = format_result(
            "oa_read",
            result("oa-read.read", summary={"scanned": 13, "eligible": 9, "skipped": 4, "requested": 999999,
                                             "target": 9, "success": 9, "failed": 0}),
        )
        self.assertEqual(unread, "姓名：张峻哲；未读OA：13条；可处理9条；跳过4条。")
        self.assertEqual(read, "OA已阅5条；剩余4条需要自己处理。")
        self.assertEqual(workflow_read, "OA已阅9条；剩余0条需要自己处理。")

    def test_oa_service_uses_oa_operations_without_roster(self):
        client = FakeUniversalClient()
        service = UniversalQueryService(client, object())
        execution = service.execute("查 我的OA", account_name="测试用户")
        service.execute("OA 已阅5条")
        self.assertEqual(client.session_calls, ["oa", "oa"])
        self.assertEqual(client.calls, [("oa-read.count", {}), ("oa-read.read", {"count": 5})])
        self.assertEqual(execution.replies, ("姓名：测试用户；未读OA：2条。",))

    def test_background_formatter_returns_one_clean_paragraph(self):
        text = format_result("background", result("personnel-info.basic", tables=[
            {"title": "基本信息", "rows": [
                {"姓名": "甲\r\n", "部门": "飞行\n部"},
                {"姓名": "乙", "部门": ""},
            ]},
            {"title": "教育经历", "rows": [{"学校": "乙"}]},
        ]))
        self.assertEqual(text, "人员背景查询结果：基本信息：姓名：甲，部门：飞行 部；姓名：乙；教育经历：学校：乙。")
        self.assertNotIn("\n", text)
        self.assertNotIn("第1条", text)

    def test_runtime_routes_queries_without_ai_and_maps_lock_type(self):
        client = FakeUniversalClient()
        roster = make_roster(self)
        runtime, fake_ai, sender = make_runtime(self, universal_query_client=client, crew_roster=roster)
        key = ConversationKey("personal", "p")
        background = runtime.handle(make_message("background", key, "查 背景 测试甲", origin="operator"))
        lock_types = runtime.handle(make_message("lock-types", key, "锁班", origin="operator"))
        lock = runtime.handle(make_message("lock", key, "锁班 测试甲 地面休息 2026/11/1-2026/11/1", origin="operator"))
        self.assertIn("请核对锁班信息", lock.replies[0])
        self.assertEqual(len(client.calls), 1)
        confirmed = runtime.handle(make_message("confirm", key, "确认", origin="operator"))

        self.assertEqual({background.route, lock_types.route, lock.route}, {"universal_query"})
        self.assertEqual(fake_ai.requests, [])
        self.assertEqual(client.session_calls, [
            "flight-portal", "flight-portal", "flight-portal", "flight-portal",
        ])
        self.assertEqual(client.calls[0], ("personnel-info.basic", {"staffNum": "298838"}))
        self.assertEqual(client.calls[-2], (
            "lock-entry.submit",
            {
                "staffnum": "298838",
                "lockType": "GROUND_REST",
                "lockTimeType": "1",
                "startDt": "2026-11-01 08:59",
                "endDt": "2026-11-01 19:59",
            },
        ))
        self.assertEqual(client.calls[-1], (
            "lock-entry.approve-pending",
            {
                "staffnum": "298838",
                "lockType": "GROUND_REST",
                "lockTimeType": "1",
                "startDt": "2026-11-01 08:59",
                "endDt": "2026-11-01 19:59",
                "lockRemark": "测试操作员:地面休息",
            },
        ))
        self.assertEqual(lock_types.replies, ("1.地面休息",))
        self.assertNotIn("代码", lock_types.replies[0])
        self.assertNotIn("\n", background.replies[0])
        self.assertEqual(confirmed.replies, (
            "锁班成功：测试甲，地面休息，2026-11-01 至 2026-11-01；已通过，状态为已锁。备注：测试操作员:地面休息。",
        ))

    def test_unknown_lock_type_does_not_submit(self):
        client = FakeUniversalClient()
        runtime, _fake_ai, _sender = make_runtime(
            self,
            universal_query_client=client,
            crew_roster=make_roster(self),
        )
        result_value = runtime.handle(make_message(
            "unknown-lock", ConversationKey("personal", "p"),
            "锁班 测试甲 不存在类型 2026/11/1-2026/11/1 备注测试", origin="operator",
        ))
        self.assertEqual(result_value.status, "completed")
        self.assertEqual(client.calls, [])
        self.assertIn("未找到唯一的锁班类型", result_value.replies[0])

    def test_universal_query_switch_can_be_disabled_without_cloud_call(self):
        client = FakeUniversalClient()
        runtime, fake_ai, sender = make_runtime(
            self,
            universal_query_client=client,
            runtime_options={"universal_query_enabled": False},
        )
        result_value = runtime.handle(make_message(
            "universal-disabled", ConversationKey("personal", "p"), "查 背景 测试甲", origin="operator",
        ))
        self.assertEqual(result_value.replies, ("万能查询功能已关闭。",))
        self.assertEqual(client.calls, [])
        self.assertEqual(fake_ai.requests, [])
        self.assertEqual(len(sender.requests), 1)

    def test_unmatched_name_never_calls_cloud(self):
        class MissingRoster:
            def resolve(self, _name):
                raise CrewRosterError("机组花名册中未找到该姓名。")

        client = FakeUniversalClient()
        runtime, fake_ai, _sender = make_runtime(
            self,
            universal_query_client=client,
            crew_roster=MissingRoster(),
        )
        result_value = runtime.handle(make_message(
            "missing-name", ConversationKey("personal", "p"), "查 背景 测试甲", origin="operator",
        ))
        self.assertEqual(result_value.replies, ("机组花名册中未找到该姓名。",))
        self.assertEqual(client.calls, [])
        self.assertEqual(client.option_calls, [])
        self.assertEqual(client.session_calls, [])
        self.assertEqual(fake_ai.requests, [])

    def test_client_requires_the_expected_cloud_session(self):
        client = UniversalQueryClient("https://example.invalid")
        client._request = lambda _method, _path: {
            "sessions": {
                "flight-portal": {"ready": True},
                "oa": {"ready": False},
            },
        }
        client.require_session("flight-portal")
        with self.assertRaisesRegex(UniversalQueryError, "OA服务未就绪"):
            client.require_session("oa")

    def test_client_uses_session_readiness_without_returning_session_details(self):
        client = UniversalQueryClient("https://example.invalid")
        client._request = lambda _method, _path: {
            "sessions": {
                "flight-portal": {
                    "ready": True,
                },
            },
        }
        self.assertIsNone(client.require_session("flight-portal"))

    def test_client_unavailable_message_points_back_to_menu(self):
        def unavailable(*_args, **_kwargs):
            raise URLError("offline")

        client = UniversalQueryClient("https://example.invalid", opener=unavailable)
        with self.assertRaisesRegex(
            UniversalQueryError,
            "万能查询服务暂时不可用，发送“菜单”查看所有功能",
        ):
            client.options("lock-types")

    def test_unready_service_does_not_send_a_query(self):
        class InvalidSessionClient(FakeUniversalClient):
            def require_session(self, system_id):
                self.session_calls.append(system_id)
                raise UniversalQueryError("OA服务未就绪，请先在 csn2api 中重新载入。")

        client = InvalidSessionClient()
        runtime, fake_ai, sender = make_runtime(self, universal_query_client=client)
        result_value = runtime.handle(make_message(
            "invalid-oa", ConversationKey("personal", "p"), "查 我的OA", origin="operator",
        ))
        self.assertEqual(result_value.replies, ("OA服务未就绪，请先在 csn2api 中重新载入。",))
        self.assertEqual(client.calls, [])
        self.assertEqual(len(sender.requests), 1)
        self.assertEqual(fake_ai.requests, [])

    def test_lock_formatter_distinguishes_success_and_conflict(self):
        pending_result = result("lock-entry.submit", summary={
            "outcome": "提交成功", "lockStatuses": ["待审批"], "remark": "备注测试",
        })
        pending = format_lock_result(
            pending_result,
            staff_name="测试甲",
            lock_label="地面休息",
            start_date="2026-11-01",
            end_date="2026-11-02",
        )
        success = format_lock_approval_result(
            result("lock-entry.approve-pending", summary={
                "outcome": "通过成功", "lockStatuses": ["已锁"], "remark": "备注测试",
            }),
            staff_name="测试甲",
            lock_label="地面休息",
            start_date="2026-11-01",
            end_date="2026-11-02",
            remark="备注测试",
        )
        conflict = format_lock_result(
            result("lock-entry.submit", summary={
                "outcome": "存在锁班冲突", "conflictCount": 1, "remark": "备注测试",
            }, tables=[
                {"id": "conflicts", "rows": [{"冲突说明": "已有排班"}]},
            ]),
            staff_name="测试甲",
            lock_label="地面休息",
            start_date="2026-11-01",
            end_date="2026-11-02",
        )
        self.assertEqual(lock_submission_state(pending_result), "pending")
        self.assertEqual(lock_result_remark(pending_result), "备注测试")
        self.assertEqual(pending, "锁班第1步完成：已提交，状态为待审批。")
        self.assertEqual(
            success,
            "锁班成功：测试甲，地面休息，2026-11-01 至 2026-11-02；已通过，状态为已锁。备注：备注测试。",
        )
        self.assertEqual(
            conflict,
            "锁班冲突：测试甲，地面休息，2026-11-01 至 2026-11-02。原因：已有排班。备注：备注测试。",
        )

    def test_lock_approval_failure_preserves_pending_fact_and_remark(self):
        client = FakeUniversalClient()
        client.approval_error = "门户通过请求失败。"
        runtime, _fake_ai, _sender = make_runtime(
            self,
            universal_query_client=client,
            crew_roster=make_roster(self),
        )
        runtime.handle(make_message(
            "approval-failed",
            ConversationKey("personal", "p"),
            "锁班 测试甲 地面休息 2026/11/1-2026/11/1 备注测试",
            origin="operator",
        ))
        result_value = runtime.handle(make_message("approval-confirm", ConversationKey("personal", "p"), "确认", origin="operator"))
        self.assertEqual(result_value.replies, (
            "锁班未完成：第一步已提交且状态为待审批，第二步未确认通过并已锁。原因：门户通过请求失败。备注：备注测试。",
        ))

    def test_roster_sync_and_exact_name_resolution(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "roster.xlsx"
            output = root / "crew_roster.json"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["员工号", "姓名"])
            sheet.append([298838, "测试甲"])
            sheet.append(["298839", "测试乙"])
            workbook.save(source)
            workbook.close()
            synced = sync_crew_roster(source, output)
            self.assertEqual(synced.entry_count, 2)
            roster = CrewRoster(output)
            self.assertEqual(roster.resolve("测试甲"), "298838")
            with self.assertRaises(CrewRosterError):
                roster.resolve("不存在")

            refreshed = Workbook()
            refreshed_sheet = refreshed.active
            refreshed_sheet.append(["员工号", "姓名"])
            refreshed_sheet.append(["298840", "测试丙"])
            refreshed.save(source)
            refreshed.close()
            sync_crew_roster(source, output)
            self.assertEqual(roster.resolve("测试丙"), "298840")

    def test_roster_duplicate_name_is_rejected_by_resolution(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "roster.xlsx"
            output = root / "crew_roster.json"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["员工号", "姓名"])
            sheet.append(["298838", "同名"])
            sheet.append(["298839", "同名"])
            workbook.save(source)
            workbook.close()
            sync_crew_roster(source, output)
            with self.assertRaisesRegex(CrewRosterError, "多个"):
                CrewRoster(output).resolve("同名")


if __name__ == "__main__":
    unittest.main()
