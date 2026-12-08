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
        "background": OperationSpec("background", "personnel-info.basic", "flight-portal", "staffNum"),
        "lock_types": OperationSpec("lock_types", None, "flight-portal"),
        "lock_prepare": OperationSpec("lock_prepare", None, "flight-portal"),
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
        return kind == "background"

    def inject_staff_number(self, kind: str, parameters: Mapping[str, object], staff_number: str) -> dict[str, object]:
        spec = self.spec(kind)
        if not spec.staff_number_field:
            raise UniversalQueryError(f"命令不需要员工号字段：{kind}")
        result = dict(parameters)
        result[spec.staff_number_field] = staff_number
        return result

    def request(self, kind: str, parameters: Mapping[str, object]) -> tuple[str, dict[str, object]]:
        spec = self.spec(kind)
        if kind == "oa_count":
            return spec.operation or "", {}
        if kind == "oa_read":
            count = int(parameters.get("count", 1) or 1)
            return spec.operation or "", {"count": max(1, count)}
        if not spec.operation:
            raise UniversalQueryError(f"命令不是直接查询操作：{kind}")
        return spec.operation, dict(parameters)


DEFAULT_CATALOG = UniversalQueryCatalog()


__all__ = ["DEFAULT_CATALOG", "OperationSpec", "UniversalQueryCatalog"]
