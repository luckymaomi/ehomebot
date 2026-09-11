from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from universal_query.client import UniversalQueryClient, UniversalQueryError
from universal_query.contracts import UniversalQueryResult
from universal_query.formatter import (
    format_annual_stats,
    format_flight_count,
    format_lock_approval_result,
    format_lock_options,
    format_lock_result,
    format_result,
    lock_result_remark,
    lock_submission_state,
)
from universal_query.parser import UniversalQueryParseError, UniversalQueryParser, parse_qualification_expression
from universal_query.roster import CrewRoster, CrewRosterError, sync_crew_roster
from universal_query.service import UniversalQueryService, universal_operation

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
        if operation == "qualification-roster.native-export":
            return result(operation, summary={"recordCount": 2}, tables=[
                {"id": "roster", "title": "人员查询结果", "rows": [{"姓名": "测试甲"}, {"姓名": "测试乙"}]},
            ])
        return result(operation, summary={"total": 2}, tables=[
            {"id": "one", "title": "结果表", "rows": [{"姓名": "测试甲", "员工号": "298838"}]},
            {"id": "two", "title": "第二张表", "rows": [{"字段": "值"}]},
        ])


class UniversalQueryTests(unittest.TestCase):
    def test_parser_normalizes_dates_and_lock_fields(self):
        flight = UniversalQueryParser.parse("查 飞行经历 测试甲 2025/1/1-2026/1/1")
        self.assertEqual(flight.kind, "flight_stats")
        self.assertEqual(flight.parameters["staff_name"], "测试甲")
        self.assertEqual(flight.parameters["startStr"], "2025-01-01")
        self.assertEqual(flight.parameters["endStr"], "2026-01-01")
        lock = UniversalQueryParser.parse("锁班 测试甲 地面休息 2026/11/1-2026/11/1 备注测试")
        self.assertEqual(lock.parameters["staff_name"], "测试甲")
        self.assertEqual(lock.parameters["lock_label"], "地面休息")
        self.assertEqual(lock.parameters["start_date"], "2026-11-01")
        self.assertEqual(lock.parameters["lockRemark"], "备注测试")
        default_remark = UniversalQueryParser.parse("锁班 测试甲 地面休息 2026/11/1-2026/11/1")
        self.assertNotIn("lockRemark", default_remark.parameters)

    def test_parser_accepts_annual_and_monthly_flight_commands(self):
        annual = UniversalQueryParser.parse("年度统计 许伟东 2026")
        whole_year = UniversalQueryParser.parse("飞了多少班 许伟东 2026")
        monthly = UniversalQueryParser.parse("飞了多少班 许伟东 2026/6-2026/9")
        single_month = UniversalQueryParser.parse("飞了多少班 许伟东 2026/6")
        self.assertEqual(annual.kind, "annual_stats")
        self.assertEqual(annual.parameters["startStr"], "2026-01-01")
        self.assertEqual(annual.parameters["endStr"], "2026-12-31")
        self.assertEqual(whole_year.kind, "flight_count")
        self.assertEqual(whole_year.parameters["start_month"], "2026-01")
        self.assertEqual(whole_year.parameters["end_month"], "2026-12")
        self.assertEqual(whole_year.parameters["endStr"], "2026-12-31")
        self.assertEqual(monthly.kind, "flight_count")
        self.assertEqual(monthly.parameters["start_month"], "2026-06")
        self.assertEqual(monthly.parameters["end_month"], "2026-09")
        self.assertEqual(monthly.parameters["endStr"], "2026-09-30")
        self.assertEqual(single_month.parameters["start_month"], single_month.parameters["end_month"])

    def test_parser_accepts_oa_commands(self):
        count = UniversalQueryParser.parse("查 我的OA")
        read = UniversalQueryParser.parse("OA 已阅5条")
        all_read = UniversalQueryParser.parse("OA 全部已阅")
        self.assertEqual(count.kind, "oa_count")
        self.assertEqual(read.parameters, {"count": 5})
        self.assertEqual(all_read.parameters, {"count": 999999})

    def test_annual_flight_formatter_uses_requested_fields(self):
        text = format_annual_stats(result("flight-stats.query", tables=[
            {"rows": [{
                "开始日期": "2026-01-01", "技术信息": "777:E类机长", "飞行经历": "207:35",
                "夜航经历": "83:03", "左座经历": "207:35", "右座经历": "0", "起落总数": "3",
                "航线起落": "3", "本场起落": "0", "飞行时间": "436:29", "模拟机": "16:00",
                "人工飞行时间": "0:30",
            }]},
        ]))
        self.assertEqual(
            text,
            "日期：2026；执飞机型：777；飞行经历：207:35；夜航经历：83:03；左座经历：207:35；"
            "右座经历：0；起落总数：3；航线起落：3；本场起落：0；飞行时间：436:29；模拟机：16:00；"
            "人工飞行时间：0:30。",
        )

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

    def test_flight_count_workflow_merges_stages_by_date_and_number(self):
        class FlightClient(FakeUniversalClient):
            def execute(self, operation, parameters):
                self.calls.append((operation, dict(parameters)))
                if operation == "flight-stats.query":
                    return result(operation, tables=[{"rows": [{
                        "飞行经历": "11:13", "左座经历": "11:13", "飞行时间": "23:04", "起落总数": "0",
                    }]}])
                return result(operation, tables=[{"rows": [
                    {"日期": "2026-09-04", "航班号": "2515", "离场": "CAN", "到达": "PIK", "飞行阶段": "起飞"},
                    {"日期": "2026-09-04", "航班号": "2515", "离场": "CAN", "到达": "PIK", "飞行阶段": "巡航"},
                    {"日期": "2026-09-06", "航班号": "2520", "离场": "PIK", "到达": "CAN", "飞行阶段": "着陆"},
                ]}])

        client = FlightClient()

        class Roster:
            def resolve(self, _name):
                return "181503"

        execution = UniversalQueryService(client, Roster()).execute("飞了多少班 许伟东 2026/9")
        self.assertIn('许伟东在2026年9月飞了"2"班', execution.replies[0])
        self.assertIn("。\n\n以下是具体航班明细：", execution.replies[0])
        self.assertIn("日期：2026-09-04；航班号：2515；离场CAN到达PIK；", execution.replies[0])
        self.assertEqual([call[0] for call in client.calls], ["flight-stats.query", "flight-detail.query-month"])

    def test_flight_count_whole_year_queries_every_month(self):
        class FlightClient(FakeUniversalClient):
            def execute(self, operation, parameters):
                self.calls.append((operation, dict(parameters)))
                return result(operation, tables=[{"rows": []}])

        class Roster:
            def resolve(self, _name):
                return "181503"

        client = FlightClient()
        execution = UniversalQueryService(client, Roster()).execute("飞了多少班 测试甲 2026")

        detail_calls = [
            parameters for operation, parameters in client.calls
            if operation == "flight-detail.query-month"
        ]
        self.assertEqual(len(detail_calls), 12)
        self.assertEqual(
            [parameters["startStr"] for parameters in detail_calls],
            [f"2026-{month:02d}" for month in range(1, 13)],
        )
        self.assertIn("2026年1月-2026年12月", execution.replies[0])

    def test_parser_accepts_caac_detail_queries(self):
        language = UniversalQueryParser.parse("查 CAAC 语言 测试甲")
        route = UniversalQueryParser.parse("查 caac 机长航线 测试甲")
        emergency = UniversalQueryParser.parse("查 cAaC 应急")
        count = UniversalQueryParser.parse("查 cAaC 注册人员")
        qualification = UniversalQueryParser.parse("查 资质 cap+rAmA")
        fo = UniversalQueryParser.parse("查 资质 Fo")
        self.assertEqual(language.kind, "caac_language")
        self.assertEqual(language.parameters, {"staff_name": "测试甲"})
        self.assertEqual(route.kind, "caac_captain_route")
        self.assertEqual(route.parameters, {"staff_name": "测试甲"})
        self.assertEqual(emergency.kind, "caac_emergency")
        self.assertEqual(emergency.parameters, {})
        self.assertEqual(count.kind, "caac_count")
        self.assertEqual(qualification.parameters["qualification_expression"], "CAP+RAMA")
        self.assertEqual(fo.parameters["qualification_expression"], "FO")

    def test_parser_accepts_personnel_detail_queries(self):
        technical = UniversalQueryParser.parse("查 技术等级 刘玉琨")
        operation = UniversalQueryParser.parse("查 运行资格 刘玉琨")
        self.assertEqual(technical.kind, "technical_level")
        self.assertEqual(technical.parameters, {"staff_name": "刘玉琨"})
        self.assertEqual(operation.kind, "operation_qualification")
        self.assertEqual(operation.parameters, {"staff_name": "刘玉琨"})

    def test_operation_defaults_cover_all_qualification_statuses(self):
        operation, parameters = universal_operation("qualification", {"operQualArray": "RAMA"})
        self.assertEqual(operation, "qualification-roster.native-export")
        self.assertEqual(parameters["fleetCdToArray"], ["777"])
        self.assertEqual(parameters["activeStatusArray"], ["ZAIZHI", "WAIBU", "TUIXIU", "LIZHI"])
        self.assertEqual(parameters["operQualArray"], "RAMA")
        self.assertEqual(
            universal_operation("annual_stats", {
                "staffNum": "181503", "startStr": "2026-01-01", "endStr": "2026-12-31", "year": "2026",
            }),
            ("flight-stats.query", {
                "staffNum": "181503", "startStr": "2026-01-01", "endStr": "2026-12-31",
            }),
        )

    def test_caac_detail_operations_use_name_workflow(self):
        self.assertEqual(
            universal_operation("caac_language", {"pilotname": "测试甲"}),
            ("caac-pilot-export.pilot-detail", {"pilotname": "测试甲"}),
        )
        self.assertEqual(
            universal_operation("caac_emergency", {"pilotname": "测试甲"}),
            ("caac-pilot-export.pilot-detail", {"pilotname": "测试甲"}),
        )

    def test_personnel_detail_operations_use_cloud_contract_parameters(self):
        self.assertEqual(
            universal_operation("technical_level", {"staffNum": "298838"}),
            ("personnel-info.technical", {"staffNum": "298838"}),
        )
        self.assertEqual(
            universal_operation("operation_qualification", {"empid": "298838"}),
            ("personnel-info.operation", {"empid": "298838"}),
        )

    def test_personnel_detail_formatter_is_compact_and_skips_empty_fields(self):
        technical = format_result("technical_level", result("personnel-info.technical", tables=[
            {"rows": [{"#": "1", "技术等级代码": "CAP", "技术等级": "机长", "水平等级": "一级", "机型": "777", "失效时间": ""}]},
        ]))
        operation = format_result("operation_qualification", result("personnel-info.operation", tables=[
            {"rows": [{"类型": "航线", "运行资格代码": "RAMA", "运行资格": "当前资格", "备注": ""}]},
        ]))
        self.assertEqual(technical, "技术等级：技术等级代码：CAP，技术等级：机长，水平等级：一级，机型：777")
        self.assertEqual(operation, "运行资格：类型：航线，运行资格代码：RAMA，运行资格：当前资格")
        self.assertNotIn("\n", technical + operation)

    def test_personnel_detail_service_resolves_name_and_uses_distinct_cloud_fields(self):
        client = FakeUniversalClient()

        class Roster:
            def resolve(self, name):
                self.name = name
                return "298838"

        service = UniversalQueryService(client, Roster())
        service.execute("查 技术等级 测试甲")
        service.execute("查 运行资格 测试甲")
        self.assertEqual(client.calls[0], ("personnel-info.technical", {"staffNum": "298838"}))
        self.assertEqual(client.calls[1], ("personnel-info.operation", {"empid": "298838"}))

    def test_fo_qualification_alias_uses_technical_level_filter(self):
        operation, parameters = universal_operation("qualification", {"qualification_term": "fo"})
        self.assertEqual(operation, "qualification-roster.native-export")
        self.assertEqual(parameters["qualTypeArray"], ["FO"])
        self.assertEqual(parameters["operQualArray"], "")
        self.assertEqual(
            universal_operation("caac_captain_route", {"pilotname": "测试甲"}),
            ("caac-pilot-export.pilot-detail", {"pilotname": "测试甲"}),
        )

    def test_qualification_expression_parser_accepts_arbitrary_union_and_difference(self):
        self.assertEqual(
            parse_qualification_expression(" cap + rama - rwAs "),
            (("CAP", "+"), ("RAMA", "+"), ("RWAS", "-")),
        )

    def test_qualification_expression_parser_rejects_empty_terms(self):
        with self.assertRaises(UniversalQueryParseError):
            parse_qualification_expression("CAP--RAMA")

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

    def test_flight_formatter_does_not_repeat_cloud_table_title(self):
        text = format_result("flight_stats", result("flight-stats.query", tables=[
            {"title": "飞行经历查询结果", "rows": [{"日期": "2026-01-01", "航班号": "CZ0001"}]},
        ]))
        self.assertEqual(text.count("飞行经历查询结果"), 1)
        self.assertTrue(text.startswith("飞行经历查询结果\n"))

    def test_caac_language_formatter_projects_license_remark(self):
        text = format_result("caac_language", result("caac-pilot-export.pilot-detail", tables=[
            {"id": "pilot-detail", "title": "飞行员详情", "rows": [{
                "englishLevel": "4", "validDate": "1882800000000",
                "chineseLevel": "6级", "licenseLimit": "According to CCAR-61.217<br>all type instructor ratings",
            }]},
        ]))
        self.assertEqual(
            text,
            "执照备注：英语语言能力 4级，无线电通信资格，有效期至 2029-08-31；"
            "汉语语言能力 6级，无线电通信资格；According to CCAR-61.217 all type instructor ratings",
        )

    def test_caac_captain_route_formatter_projects_route_rows_without_internal_id(self):
        text = format_result("caac_captain_route", result("caac-pilot-export.pilot-detail", tables=[
            {"id": "detail-jzhxinfos", "title": "jzhxinfos", "rows": [{
                "CHECKLINE": "广州-重庆", "EXAMINER": "谭健", "CHECKDATE": "1773417600000",
                "LASTEXPDATE": "1803916800000", "RESULT": "正常", "CHECK_ID": "internal-id",
            }]},
        ]))
        self.assertEqual(
            text,
            "机长航线：检查航段：广州-重庆；检查员：谭健；检查日期：2026-03-14；"
            "到期日期：2027-03-02；检查状态：正常",
        )

    def test_caac_emergency_formatter_projects_emergency_survival_records(self):
        text = format_result("caac_emergency", result("caac-pilot-export.pilot-detail", tables=[
            {"id": "detail-yjscinfos", "title": "yjscinfos", "rows": [{
                "CHECKPLACE": "南航广州培训中心", "CHECKDATE": "2024-11-26",
                "LASTEXPDATE": "2026-12-25", "RESULT": "1", "CHECK_ID": "TR44549",
                "EXAMINER": "不应展示", "CHECKLINE": "不应展示",
            }]},
        ]))
        self.assertEqual(
            text,
            "应急生存：\n1. 训练地点：南航广州培训中心；训练日期：2024-11-26；"
            "到期日期：2026-12-25；检查状态：1；检查记录ID：TR44549",
        )
        self.assertEqual(
            format_result("caac_emergency", result("caac-pilot-export.pilot-detail", tables=[])),
            "应急生存：无记录。",
        )

    def test_caac_detail_commands_require_caac_session_and_pass_name(self):
        client = FakeUniversalClient()
        service = UniversalQueryService(client, object())
        execution = service.execute("查 CAAC 语言 测试甲")
        self.assertEqual(len(execution.replies), 1)
        self.assertEqual(client.session_calls, ["caac-fsop"])
        self.assertEqual(client.calls, [("caac-pilot-export.pilot-detail", {"pilotname": "测试甲"})])

    def test_caac_emergency_uses_current_account_name(self):
        client = FakeUniversalClient()
        service = UniversalQueryService(client, object())
        execution = service.execute("查 CAAC 应急", account_name="测试甲")
        self.assertEqual(len(execution.replies), 1)
        self.assertEqual(client.session_calls, ["caac-fsop"])
        self.assertEqual(client.calls, [("caac-pilot-export.pilot-detail", {"pilotname": "测试甲"})])
        with self.assertRaisesRegex(UniversalQueryError, "账号名称"):
            service.execute("查 CAAC 应急")

    def test_qualification_formatter_returns_names_only(self):
        text = format_result("qualification", result("qualification-roster.native-export", summary={"recordCount": 3}, tables=[
            {"rows": [{"姓名": "张三", "员工号": "1"}, {"姓名": "李四"}, {"姓名": "张三"}, {"姓名": "王五"}]},
        ]))
        self.assertEqual(text, "总计3人\n张三 李四 王五")

    def test_qualification_expression_unions_deduplicates_and_subtracts(self):
        class ExpressionClient(FakeUniversalClient):
            names = {
                "CAP": ["张三", "李四"],
                "RAMA": ["李四", "王五"],
                "RWAS": ["李四"],
            }

            def execute(self, operation, parameters):
                self.calls.append((operation, dict(parameters)))
                if operation == "qualification-roster.native-export":
                    term = parameters.get("operQualArray") or "CAP"
                    return result(operation, tables=[
                        {"rows": [{"姓名": name} for name in self.names[str(term)]]},
                    ])
                return super().execute(operation, parameters)

        client = ExpressionClient()
        runtime, _fake_ai, _sender = make_runtime(self, universal_query_client=client)
        value = runtime.handle(make_message(
            "qualification-expression",
            ConversationKey("personal", "p"),
            "查 资质 CAP+RAMA-RWAS",
            origin="operator",
        ))
        self.assertEqual(value.replies, ("总计2人\n张三 王五",))
        self.assertEqual(
            [call[1].get("operQualArray") or "CAP" for call in client.calls],
            ["CAP", "RAMA", "RWAS"],
        )

    def test_qualification_expression_rejects_subtraction_when_rhs_is_larger(self):
        class ExpressionClient(FakeUniversalClient):
            names = {"CAP": ["张三"], "RAMA": ["李四", "王五"]}

            def execute(self, operation, parameters):
                self.calls.append((operation, dict(parameters)))
                if operation == "qualification-roster.native-export":
                    term = parameters.get("operQualArray") or "CAP"
                    return result(operation, tables=[
                        {"rows": [{"姓名": name} for name in self.names[str(term)]]},
                    ])
                return super().execute(operation, parameters)

        client = ExpressionClient()
        runtime, fake_ai, _sender = make_runtime(self, universal_query_client=client)
        value = runtime.handle(make_message(
            "qualification-expression-rejected",
            ConversationKey("personal", "p"),
            "查 资质 CAP-RAMA",
            origin="operator",
        ))
        self.assertEqual(value.replies, ("减法已拒绝：被减集合 RAMA 共 2 人，大于当前集合 1 人。",))
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(fake_ai.requests, [])

    def test_runtime_routes_queries_without_ai_and_maps_lock_type(self):
        client = FakeUniversalClient()
        class FakeRoster:
            def resolve(self, name):
                self.name = name
                return "298838"

        roster = FakeRoster()
        runtime, fake_ai, sender = make_runtime(self, universal_query_client=client, crew_roster=roster)
        key = ConversationKey("personal", "p")
        flight = runtime.handle(make_message("flight", key, "查 飞行经历 测试甲 2025/1/1-2026/1/1", origin="operator"))
        background = runtime.handle(make_message("background", key, "查 背景 测试甲", origin="operator"))
        qualification = runtime.handle(make_message("qualification", key, "查 资质 RAMA", origin="operator"))
        caac = runtime.handle(make_message("caac", key, "查 CAAC 注册人员", origin="operator"))
        lock_types = runtime.handle(make_message("lock-types", key, "锁班", origin="operator"))
        lock = runtime.handle(make_message("lock", key, "锁班 测试甲 地面休息 2026/11/1-2026/11/1", origin="operator"))

        self.assertEqual({flight.route, background.route, qualification.route, caac.route, lock_types.route, lock.route}, {"universal_query"})
        self.assertEqual(fake_ai.requests, [])
        self.assertEqual(roster.name, "测试甲")
        self.assertEqual(client.session_calls, [
            "flight-portal", "flight-portal", "flight-portal", "caac-fsop", "flight-portal", "flight-portal",
        ])
        self.assertEqual(client.calls[0][0], "flight-stats.query")
        self.assertEqual(client.calls[1][0], "personnel-info.basic")
        self.assertEqual(client.calls[2][1]["operQualArray"], "RAMA")
        self.assertEqual(client.calls[3][0], "caac-pilot-export.pilot-list")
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
        self.assertEqual(qualification.replies, ("总计2人\n测试甲 测试乙",))
        self.assertEqual(caac.replies, ("2",))
        self.assertEqual(lock.replies, (
            "锁班成功：测试甲，地面休息，2026-11-01 至 2026-11-01；已通过，状态为已锁。备注：测试操作员:地面休息。",
        ))

    def test_unknown_lock_type_does_not_submit(self):
        client = FakeUniversalClient()
        runtime, _fake_ai, _sender = make_runtime(
            self,
            universal_query_client=client,
            crew_roster=type("Roster", (), {"resolve": lambda _self, _name: "298838"})(),
        )
        result_value = runtime.handle(make_message(
            "unknown-lock", ConversationKey("personal", "p"),
            "锁班 测试甲 不存在类型 2026/11/1-2026/11/1 备注测试", origin="operator",
        ))
        self.assertEqual(result_value.status, "completed")
        self.assertEqual(client.calls, [])
        self.assertIn("未找到锁班类型", result_value.replies[0])

    def test_universal_query_switch_can_be_disabled_without_cloud_call(self):
        client = FakeUniversalClient()
        runtime, fake_ai, sender = make_runtime(
            self,
            universal_query_client=client,
            runtime_options={"universal_query_enabled": False},
        )
        result_value = runtime.handle(make_message(
            "universal-disabled", ConversationKey("personal", "p"), "查 CAAC 注册人员", origin="operator",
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
                "caac-fsop": {"ready": False},
            },
        }
        client.require_session("flight-portal")
        with self.assertRaisesRegex(UniversalQueryError, "CAAC服务未就绪"):
            client.require_session("caac-fsop")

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
                raise UniversalQueryError("CAAC服务未就绪，请先在 csn2api 中重新载入。")

        client = InvalidSessionClient()
        runtime, fake_ai, sender = make_runtime(self, universal_query_client=client)
        result_value = runtime.handle(make_message(
            "invalid-caac", ConversationKey("personal", "p"), "查 CAAC 注册人员", origin="operator",
        ))
        self.assertEqual(result_value.replies, ("CAAC服务未就绪，请先在 csn2api 中重新载入。",))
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
            crew_roster=type("Roster", (), {"resolve": lambda _self, _name: "298838"})(),
        )
        result_value = runtime.handle(make_message(
            "approval-failed",
            ConversationKey("personal", "p"),
            "锁班 测试甲 地面休息 2026/11/1-2026/11/1 备注测试",
            origin="operator",
        ))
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

    def test_caac_formatter_only_returns_total(self):
        text = format_result("caac_count", result("caac-pilot-export.pilot-list", summary={"total": 1234}, tables=[{"rows": [{"姓名": "不应展示"}]}]))
        self.assertEqual(text, "1234")


if __name__ == "__main__":
    unittest.main()
