"""机器人命令到 csn2api 操作的本地目录。

csn2api 的 ``/operations`` 是云端操作和参数的事实源；本目录只保存机器人
自然语言命令需要的路由信息和员工号字段映射，不复制 HTTP 请求定义。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .client import UniversalQueryError


@dataclass(frozen=True, slots=True)
class OperationSpec:
    kind: str
    operation: str | None
    system_id: str
    staff_number_field: str | None = None


class UniversalQueryCatalog:
    """按命令类型提供系统归属、员工字段和云端 operation 路由。"""

    _SPECS = {
        "flight_stats": OperationSpec("flight_stats", "flight-stats.query", "flight-portal", "staffNum"),
        "annual_stats": OperationSpec("annual_stats", "flight-stats.query", "flight-portal", "staffNum"),
        "flight_count": OperationSpec("flight_count", None, "flight-portal", "staffNum"),
        "flight_detail": OperationSpec("flight_detail", "flight-detail.query-month", "flight-portal", "staffNum"),
        "background": OperationSpec("background", "personnel-info.basic", "flight-portal", "staffNum"),
        "technical_level": OperationSpec("technical_level", "personnel-info.technical", "flight-portal", "staffNum"),
        "operation_qualification": OperationSpec(
            "operation_qualification", "personnel-info.operation", "flight-portal", "empid"
        ),
        "qualification": OperationSpec("qualification", "qualification-roster.native-export", "flight-portal"),
        "lock_types": OperationSpec("lock_types", None, "flight-portal"),
        "lock_submit": OperationSpec("lock_submit", None, "flight-portal", "staffnum"),
        "caac_count": OperationSpec("caac_count", "caac-pilot-export.pilot-list", "caac-fsop"),
        "caac_language": OperationSpec("caac_language", "caac-pilot-export.pilot-detail", "caac-fsop"),
        "caac_captain_route": OperationSpec("caac_captain_route", "caac-pilot-export.pilot-detail", "caac-fsop"),
        "caac_emergency": OperationSpec("caac_emergency", "caac-pilot-export.pilot-detail", "caac-fsop"),
        "oa_count": OperationSpec("oa_count", "oa-read.count", "oa"),
        "oa_read": OperationSpec("oa_read", "oa-read.read", "oa"),
    }

    def spec(self, kind: str) -> OperationSpec:
        try:
            return self._SPECS[kind]
        except KeyError as error:
            raise UniversalQueryError("不支持的万能查询类型。") from error

    def system_id(self, kind: str) -> str:
        return self.spec(kind).system_id

    def needs_roster(self, kind: str) -> bool:
        return kind in {
            "flight_stats",
            "annual_stats",
            "flight_count",
            "background",
            "technical_level",
            "operation_qualification",
            "lock_submit",
        }

    def inject_staff_number(self, kind: str, parameters: Mapping[str, object], staff_number: str) -> dict[str, object]:
        spec = self.spec(kind)
        if not spec.staff_number_field:
            raise UniversalQueryError(f"命令不需要员工号字段：{kind}")
        result = dict(parameters)
        result[spec.staff_number_field] = staff_number
        return result

    def request(self, kind: str, parameters: Mapping[str, object]) -> tuple[str, dict[str, object]]:
        spec = self.spec(kind)
        if kind == "qualification":
            return self._qualification_request(parameters)
        if kind == "annual_stats":
            return spec.operation or "", {
                "staffNum": parameters.get("staffNum", ""),
                "startStr": parameters.get("startStr", ""),
                "endStr": parameters.get("endStr", ""),
            }
        if kind == "caac_count":
            return spec.operation or "", {"page": 1, "rows": 1}
        if kind == "oa_count":
            return spec.operation or "", {}
        if kind == "oa_read":
            count = int(parameters.get("count", 1) or 1)
            return spec.operation or "", {"count": max(1, count)}
        if kind in {"caac_language", "caac_captain_route", "caac_emergency"}:
            pilot_name = str(parameters.get("staff_name") or parameters.get("pilotname") or "").strip()
            if not pilot_name:
                raise UniversalQueryError("CAAC 查询姓名不能为空。")
            return spec.operation or "", {"pilotname": pilot_name}
        if not spec.operation:
            raise UniversalQueryError(f"命令不是直接查询操作：{kind}")
        return spec.operation, dict(parameters)

    @staticmethod
    def _qualification_request(parameters: Mapping[str, object]) -> tuple[str, dict[str, object]]:
        term = str(parameters.get("qualification_term") or parameters.get("operQualArray") or "").strip().upper()
        if not term:
            raise UniversalQueryError("资质表达式不能为空。")
        request: dict[str, object] = {
            "fleetCdToArray": ["777"],
            "activeStatusArray": ["ZAIZHI", "WAIBU", "TUIXIU", "LIZHI"],
        }
        if term in {"CAP", "FO"}:
            request["qualTypeArray"] = [term]
            request["operQualArray"] = ""
        else:
            request["operQualArray"] = term
        return "qualification-roster.native-export", request


DEFAULT_CATALOG = UniversalQueryCatalog()


def universal_operation(kind: str, parameters: Mapping[str, object]) -> tuple[str, dict[str, object]]:
    """构造单个云端 operation 请求；保留为 Service 的稳定模块函数入口。"""

    return DEFAULT_CATALOG.request(kind, parameters)


__all__ = ["DEFAULT_CATALOG", "OperationSpec", "UniversalQueryCatalog", "universal_operation"]
