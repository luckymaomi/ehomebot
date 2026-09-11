from __future__ import annotations

import json
import time
from threading import Lock
from dataclasses import dataclass
from datetime import date
from collections.abc import Mapping
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class TrainingArrangementError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class TrainingCategory:
    group: str
    subjects: tuple[str, ...]
    codes: tuple[str, ...]


DEFAULT_TRAINING_CATEGORIES = (
    TrainingCategory("区域航线", ("特殊区域、航路和机场训练",), ("tsqyhxhjcxl",)),
    TrainingCategory("区域报务", ("英语通信单飞航线检查",), ("yytxdfhxjc",)),
    TrainingCategory("副驾驶转A2", ("副驾驶转标准训练(A2)",), ("fjszbzxlA2",)),
    TrainingCategory("副驾驶转B", ("副驾驶转标准训练(B)",), ("fjszbzxlB",)),
    TrainingCategory("副驾驶转C", ("副驾驶转标准训练(C)",), ("fjszbzxlC",)),
    TrainingCategory("副驾驶转D", ("副驾驶转标准训练(D)",), ("fjszbzxlD1",)),
    TrainingCategory("机长年度", ("机长年度航线检查",), ("jznd",)),
    TrainingCategory(
        "航线一检",
        ("STC机长转机型一级航检", "非STC机长转机型一级航检（大转重）", "非STC机长转机型一级航检（非大转重）"),
        ("stcjzzjxyj", "fstcjzzjxyjhjdgz", "fstcjzzjxyjhjfdgz"),
    ),
    TrainingCategory("航线二检", ("非STC机长转机型二级航检",), ("jzzjxejhj",)),
    TrainingCategory("机长转C", ("机长等级训练B转C",), ("jzdjxlBC",)),
    TrainingCategory("机长转D", ("机长等级训练C转D",), ("jzdjxlCD",)),
)


@dataclass(frozen=True, slots=True)
class TrainingPeriodStat:
    label: str
    count: int
    passed: int

    @property
    def rate(self) -> str:
        if self.count <= 0:
            return "/"
        value = self.passed * 100 / self.count
        return f"{value:.1f}".rstrip("0").rstrip(".") + "%"


@dataclass(frozen=True, slots=True)
class TrainingCategoryStat:
    category: TrainingCategory
    periods: tuple[TrainingPeriodStat, ...]

    def format(self) -> str:
        display_labels = {"周": "本周", "月": "本月", "年": "年度"}
        values = "；".join(
            f"{display_labels.get(period.label, period.label)}{period.count}人次 / {period.rate}（人/通过率）"
            for period in self.periods
        )
        return f"类型：{self.category.group}：{values}"


class TrainingArrangementClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 20.0,
        poll_seconds: float = 1.0,
        poll_timeout_seconds: float = 180.0,
        opener=urlopen,
        sleeper=time.sleep,
    ):
        self.base_url = str(base_url or "").rstrip("/")
        self.timeout_seconds = max(0.1, float(timeout_seconds))
        self.poll_seconds = max(0.05, float(poll_seconds))
        self.poll_timeout_seconds = max(1.0, float(poll_timeout_seconds))
        self._opener = opener
        self._sleeper = sleeper
        self._lock = Lock()

    def query(self, category: TrainingCategory, *, end_date: date) -> TrainingCategoryStat:
        if not self.base_url:
            raise TrainingArrangementError("航线检查统计服务地址未配置")
        with self._lock:
            return self._query(category, end_date=end_date)

    def _query(self, category: TrainingCategory, *, end_date: date) -> TrainingCategoryStat:
        period_rows: dict[str, list[Mapping[str, object]]] = {}
        for code in category.codes:
            for label, rows in self._query_code(code, end_date=end_date).items():
                period_rows.setdefault(label, []).extend(rows)
        periods = tuple(
            TrainingPeriodStat(
                label,
                len(rows),
                sum(1 for row in rows if str(row.get("训练状态") or "").strip() == "完成"),
            )
            for label, rows in period_rows.items()
        )
        if not periods:
            raise TrainingArrangementError("航线检查统计服务未返回有效周期数据")
        return TrainingCategoryStat(category, periods)

    def _query_code(self, code: str, *, end_date: date) -> dict[str, list[Mapping[str, object]]]:
        self._request(
            "POST",
            "/api/run",
            {"category": code, "dateRange": "all", "endDate": end_date.isoformat()},
        )
        deadline = time.monotonic() + self.poll_timeout_seconds
        while time.monotonic() < deadline:
            state = self._request("GET", "/api/status")
            phase = str(state.get("phase") or "")
            if phase == "completed":
                return self._rows_from_state(state)
            if phase in {"failed", "terminated", "session_expired"}:
                raise TrainingArrangementError(str(state.get("message") or "航线检查统计查询失败"))
            self._sleeper(self.poll_seconds)
        raise TrainingArrangementError("航线检查统计查询超时，请稍后重试")

    def _request(self, method: str, path: str, payload: Mapping[str, object] | None = None) -> dict[str, object]:
        body = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            body = json.dumps(dict(payload), ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        request = Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with self._opener(request, timeout=self.timeout_seconds) as response:
                value = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, OSError, TimeoutError, json.JSONDecodeError) as exc:
            raise TrainingArrangementError("航线检查统计服务暂时不可用，请发送“菜单”查看所有功能。") from exc
        if not isinstance(value, dict):
            raise TrainingArrangementError("航线检查统计服务返回格式无效")
        return value

    @staticmethod
    def _rows_from_state(state: Mapping[str, object]) -> dict[str, list[Mapping[str, object]]]:
        results = state.get("results")
        if not isinstance(results, list):
            raise TrainingArrangementError("航线检查统计服务未返回结果")
        periods: dict[str, list[Mapping[str, object]]] = {}
        for result in results:
            if not isinstance(result, Mapping):
                continue
            label = str(result.get("label") or "").strip()
            rows = result.get("rows")
            if not label or not isinstance(rows, list):
                continue
            periods[label] = [row for row in rows if isinstance(row, Mapping)]
        if not periods:
            raise TrainingArrangementError("航线检查统计服务未返回有效周期数据")
        return periods


__all__ = [
    "DEFAULT_TRAINING_CATEGORIES",
    "TrainingArrangementClient",
    "TrainingArrangementError",
    "TrainingCategory",
    "TrainingCategoryStat",
    "TrainingPeriodStat",
]
