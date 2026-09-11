from __future__ import annotations

from collections.abc import Mapping
from datetime import date

from .catalog import UniversalQueryCatalog
from .client import UniversalQueryClient
from .contracts import UniversalQueryResult
from .formatter import format_flight_count


class FlightCountWorkflow:
    """查询月度明细并将同一日期航班的多个飞行阶段合并为一班。"""

    def __init__(self, client: UniversalQueryClient, catalog: UniversalQueryCatalog):
        self.client = client
        self.catalog = catalog

    def execute(self, parameters: Mapping[str, object], staff_name: str) -> str:
        staff_number = str(parameters.get("staffNum") or "").strip()
        start_month = date.fromisoformat(f"{parameters['start_month']}-01")
        end_month = date.fromisoformat(f"{parameters['end_month']}-01")
        stats_operation, stats_parameters = self.catalog.request(
            "annual_stats",
            {
                "staffNum": staff_number,
                "startStr": parameters["startStr"],
                "endStr": parameters["endStr"],
            },
        )
        stats = self.client.execute(stats_operation, stats_parameters)
        rows: list[Mapping[str, object]] = []
        current = start_month
        while current <= end_month:
            operation, request = self.catalog.request(
                "flight_detail",
                {
                    "staffNum": staff_number,
                    "staffName": staff_name,
                    "startStr": current.strftime("%Y-%m"),
                },
            )
            rows.extend(_table_rows(self.client.execute(operation, request)))
            current = date(current.year + 1, 1, 1) if current.month == 12 else date(current.year, current.month + 1, 1)
        return format_flight_count(stats, rows, staff_name, start_month, end_month)


def _table_rows(result: UniversalQueryResult) -> list[Mapping[str, object]]:
    tables = result.result.get("tables")
    rows: list[Mapping[str, object]] = []
    for table in tables if isinstance(tables, list) else []:
        if not isinstance(table, Mapping):
            continue
        table_rows = table.get("rows")
        if isinstance(table_rows, list):
            rows.extend(row for row in table_rows if isinstance(row, Mapping))
    return rows


__all__ = ["FlightCountWorkflow"]
