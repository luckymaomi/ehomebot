from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.runtime import _universal_operation
from universal_query.contracts import UniversalQueryResult
from universal_query.formatter import format_lock_options, format_result
from universal_query.parser import UniversalQueryParser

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


class FakeUniversalClient:
    def __init__(self):
        self.calls = []
        self.option_calls = []
        self.lock_options = [
            {"value": "GROUND_REST", "label": "地面休息", "displayLabel": "地面休息", "dateSplitFlag": "0"},
        ]

    def options(self, source):
        self.option_calls.append(source)
        return self.lock_options

    def execute(self, operation, parameters):
        self.calls.append((operation, dict(parameters)))
        if operation == "lock-entry.submit":
            return result(operation, summary={"outcome": "提交成功"}, tables=[
                {"id": "results", "title": "普通结果", "rows": [{"锁班状态": "待审批"}]},
            ])
        return result(operation, tables=[
            {"id": "one", "title": "结果表", "rows": [{"姓名": "测试甲", "员工号": "298838"}]},
            {"id": "two", "title": "第二张表", "rows": [{"字段": "值"}]},
        ])

    def execute_all(self, operation, parameters):
        self.calls.append((operation, dict(parameters)))
        return result(operation, summary={"total": 2}, tables=[
            {"id": "roster", "title": "人员查询结果", "rows": [{"员工号": "298838"}, {"员工号": "298839"}]},
        ])


class UniversalQueryTests(unittest.TestCase):
    def test_parser_normalizes_dates_and_lock_fields(self):
        flight = UniversalQueryParser.parse("查 飞行经历 298838 2025/1/1-2026/1/1")
        self.assertEqual(flight.kind, "flight_stats")
        self.assertEqual(flight.parameters["startStr"], "2025-01-01")
        self.assertEqual(flight.parameters["endStr"], "2026-01-01")
        lock = UniversalQueryParser.parse("锁班 298838 地面休息 2026/11/1-2026/11/1 备注测试")
        self.assertEqual(lock.parameters["lock_label"], "地面休息")
        self.assertEqual(lock.parameters["start_date"], "2026-11-01")
        self.assertEqual(lock.parameters["lockRemark"], "备注测试")

    def test_operation_defaults_cover_all_qualification_statuses(self):
        operation, parameters = _universal_operation("qualification", {"operQualArray": "RAMA"})
        self.assertEqual(operation, "qualification-roster.query")
        self.assertEqual(parameters["fleetCdToArray"], ["777"])
        self.assertEqual(parameters["activeStatusArray"], ["ZAIZHI", "WAIBU", "TUIXIU", "LIZHI"])
        self.assertEqual(parameters["operQualArray"], "RAMA")

    def test_formatter_keeps_every_table_in_separate_paragraph(self):
        text = format_result("background", result("personnel-info.basic", tables=[
            {"title": "基本信息", "rows": [{"姓名": "甲"}]},
            {"title": "教育经历", "rows": [{"学校": "乙"}]},
        ]))
        self.assertIn("基本信息", text)
        self.assertIn("教育经历", text)
        self.assertIn("\n\n教育经历", text)

    def test_runtime_routes_queries_without_ai_and_maps_lock_type(self):
        client = FakeUniversalClient()
        runtime, fake_ai, sender = make_runtime(self, universal_query_client=client)
        key = ConversationKey("personal", "p")
        flight = runtime.handle(make_message("flight", key, "查 飞行经历 298838 2025/1/1-2026/1/1", origin="operator"))
        background = runtime.handle(make_message("background", key, "查 背景 298838", origin="operator"))
        qualification = runtime.handle(make_message("qualification", key, "查 资质 RAMA", origin="operator"))
        caac = runtime.handle(make_message("caac", key, "查 CAAC 注册人员", origin="operator"))
        lock_types = runtime.handle(make_message("lock-types", key, "锁班", origin="operator"))
        lock = runtime.handle(make_message("lock", key, "锁班 298838 地面休息 2026/11/1-2026/11/1 备注测试", origin="operator"))

        self.assertEqual({flight.route, background.route, qualification.route, caac.route, lock_types.route, lock.route}, {"universal_query"})
        self.assertEqual(fake_ai.requests, [])
        self.assertEqual(client.calls[0][0], "flight-stats.query")
        self.assertEqual(client.calls[1][0], "personnel-info.basic")
        self.assertEqual(client.calls[2][1]["operQualArray"], "RAMA")
        self.assertEqual(client.calls[3][0], "caac-pilot-export.pilot-list")
        self.assertEqual(client.calls[-1], (
            "lock-entry.submit",
            {
                "staffnum": "298838",
                "lockType": "GROUND_REST",
                "lockTimeType": "1",
                "startDt": "2026-11-01 08:59",
                "endDt": "2026-11-01 19:59",
                "lockRemark": "备注测试",
            },
        ))
        self.assertIn("地面休息", lock_types.replies[0])
        self.assertTrue(sender.requests)

    def test_unknown_lock_type_does_not_submit(self):
        client = FakeUniversalClient()
        runtime, _fake_ai, _sender = make_runtime(self, universal_query_client=client)
        result_value = runtime.handle(make_message(
            "unknown-lock", ConversationKey("personal", "p"),
            "锁班 298838 不存在类型 2026/11/1-2026/11/1 备注测试", origin="operator",
        ))
        self.assertEqual(result_value.status, "completed")
        self.assertEqual(client.calls, [])
        self.assertIn("未找到锁班类型", result_value.replies[0])

    def test_caac_formatter_only_returns_total(self):
        text = format_result("caac_count", result("caac-pilot-export.pilot-list", summary={"total": 1234}, tables=[{"rows": [{"姓名": "不应展示"}]}]))
        self.assertEqual(text, "CAAC 当前注册人员总数：1234 人")


if __name__ == "__main__":
    unittest.main()
