"""资质查询的并集、差集和去重工作流。"""

from __future__ import annotations

from collections.abc import Mapping

from .catalog import UniversalQueryCatalog
from .client import UniversalQueryClient, UniversalQueryError
from .formatter import format_qualification_names, qualification_names
from .parser import parse_qualification_expression


class QualificationWorkflow:
    def __init__(self, client: UniversalQueryClient, catalog: UniversalQueryCatalog):
        self.client = client
        self.catalog = catalog

    def execute(self, parameters: Mapping[str, object]) -> str:
        expression = str(parameters.get("qualification_expression") or "")
        terms = parse_qualification_expression(expression)
        names: list[str] = []
        for index, (term, operator) in enumerate(terms):
            operation, request_parameters = self.catalog.request(
                "qualification", {"qualification_term": term}
            )
            current = qualification_names(self.client.execute(operation, request_parameters))
            if index == 0:
                names = current
                continue
            if operator == "+":
                known = set(names)
                names.extend(name for name in current if name not in known)
                continue
            if len(current) > len(names):
                raise UniversalQueryError(
                    f"减法已拒绝：被减集合 {term} 共 {len(current)} 人，大于当前集合 {len(names)} 人。"
                )
            excluded = set(current)
            names = [name for name in names if name not in excluded]
        return format_qualification_names(names)


__all__ = ["QualificationWorkflow"]
