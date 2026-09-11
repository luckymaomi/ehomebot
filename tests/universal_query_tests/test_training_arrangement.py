from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.contracts import ConversationKey
from support.runtime_factory import make_message, make_runtime
from universal_query.training_arrangement import (
    DEFAULT_TRAINING_CATEGORIES,
    TrainingArrangementClient,
    TrainingArrangementError,
    TrainingCategoryStat,
    TrainingPeriodStat,
)


class TrainingArrangementTests(unittest.TestCase):
    def test_client_runs_one_category_and_counts_completed_rows_by_period(self):
        client = TrainingArrangementClient("http://training.test", sleeper=lambda _seconds: None)
        calls = []
        completed = {"phase": "completed", "results": [
            {"label": "周", "rows": [{"训练状态": "完成"}, {"训练状态": "未完成"}]},
            {"label": "月", "rows": []},
            {"label": "年", "rows": [{"训练状态": "完成"}]},
        ]}

        def request(method, path, payload=None):
            calls.append((method, path, payload))
            return {"phase": "running"} if path == "/api/run" else completed

        client._request = request
        value = client.query(DEFAULT_TRAINING_CATEGORIES[0], end_date=date(2026, 9, 11))

        self.assertEqual(calls[0], (
            "POST",
            "/api/run",
            {"category": "tsqyhxhjcxl", "dateRange": "all", "endDate": "2026-09-11"},
        ))
        self.assertEqual([(period.label, period.count, period.passed, period.rate) for period in value.periods], [
            ("周", 2, 1, "50%"), ("月", 0, 0, "/"), ("年", 1, 1, "100%"),
        ])
        self.assertEqual(
            value.format(),
            "类型：区域航线：本周2人次 / 50%（人/通过率）；本月0人次 / /（人/通过率）；年度1人次 / 100%（人/通过率）",
        )

    def test_client_merges_three_subjects_into_one_category_result(self):
        client = TrainingArrangementClient("http://training.test", sleeper=lambda _seconds: None)
        calls = []
        active_code = ""
        rows_by_code = {
            "stcjzzjxyj": [{"训练状态": "完成"}],
            "fstcjzzjxyjhjdgz": [{"训练状态": "未完成"}],
            "fstcjzzjxyjhjfdgz": [{"训练状态": "完成"}, {"训练状态": "完成"}],
        }

        def request(method, path, payload=None):
            nonlocal active_code
            calls.append((method, path, payload))
            if path == "/api/run":
                active_code = str((payload or {}).get("category"))
                return {"phase": "running"}
            rows = rows_by_code.get(active_code, [])
            return {"phase": "completed", "results": [{"label": "周", "rows": rows}]}

        client._request = request
        value = client.query(DEFAULT_TRAINING_CATEGORIES[7], end_date=date(2026, 9, 11))

        self.assertEqual(
            [call[2]["category"] for call in calls if call[0] == "POST"],
            ["stcjzzjxyj", "fstcjzzjxyjhjdgz", "fstcjzzjxyjhjfdgz"],
        )
        self.assertEqual(value.periods, (TrainingPeriodStat("周", 4, 3),))

    def test_client_stops_on_terminal_failure(self):
        client = TrainingArrangementClient("http://training.test", sleeper=lambda _seconds: None)
        client._request = lambda _method, path, _payload=None: (
            {"phase": "running"} if path == "/api/run" else {"phase": "session_expired", "message": "登录已失效"}
        )
        with self.assertRaisesRegex(TrainingArrangementError, "登录已失效"):
            client.query(DEFAULT_TRAINING_CATEGORIES[0], end_date=date(2026, 9, 11))

    def test_runtime_sends_receipt_then_one_result_for_every_subject_without_ai(self):
        class TrainingService:
            def __init__(self):
                self.calls = []

            def query(self, category, *, end_date):
                self.calls.append((category, end_date))
                return TrainingCategoryStat(
                    category,
                    (
                        TrainingPeriodStat("周", 1, 1),
                        TrainingPeriodStat("月", 2, 1),
                        TrainingPeriodStat("年", 3, 3),
                    ),
                )

        training = TrainingService()
        runtime, fake_ai, sender = make_runtime(self, training_arrangement=training)
        result = runtime.handle(make_message(
            "training-stats", ConversationKey("personal", "p"), "统计 航线检查", origin="operator",
        ))

        self.assertEqual(result.status, "completed")
        self.assertEqual(result.route, "training_stats")
        self.assertEqual(len(training.calls), 11)
        self.assertEqual(len(result.replies), 12)
        self.assertTrue(result.replies[0].startswith("收到，正在查询。日期截止今日（"))
        self.assertIn("区域航线：特殊区域、航路和机场训练", result.replies[0])
        self.assertEqual(result.replies[1], "类型：区域航线：本周1人次 / 100%（人/通过率）；本月2人次 / 50%（人/通过率）；年度3人次 / 100%（人/通过率）")
        self.assertEqual([request.source_message_id for request in sender.requests], [
            f"training-stats:reply:{position}" for position in range(1, 13)
        ])
        self.assertEqual(fake_ai.requests, [])

    def test_runtime_stops_after_first_training_service_failure(self):
        class TrainingService:
            def __init__(self):
                self.calls = 0

            def query(self, _category, *, end_date):
                self.calls += 1
                raise TrainingArrangementError("训练服务暂时不可用")

        training = TrainingService()
        runtime, fake_ai, sender = make_runtime(self, training_arrangement=training)
        result = runtime.handle(make_message(
            "training-stats-failed", ConversationKey("personal", "p"), "统计 航线检查", origin="operator",
        ))

        self.assertEqual(result.reason, "training_stats_failed")
        self.assertEqual(training.calls, 1)
        self.assertEqual(len(result.replies), 2)
        self.assertIn("训练服务暂时不可用", result.replies[-1])
        self.assertEqual(len(sender.requests), 2)
        self.assertEqual(fake_ai.requests, [])


if __name__ == "__main__":
    unittest.main()
