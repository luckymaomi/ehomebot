from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from .client import UniversalQueryClient, UniversalQueryError
from .formatter import (
    format_lock_approval_failure,
    format_lock_approval_result,
    format_lock_options,
    format_lock_result,
    format_qualification_names,
    format_result,
    lock_result_remark,
    lock_submission_state,
    qualification_names,
)
from .parser import UniversalQueryParser, parse_qualification_expression
from .roster import CrewRoster


@dataclass(frozen=True, slots=True)
class UniversalQueryExecution:
    """业务层查询结果；消息投递由 Runtime 持有。"""

    notice: str
    replies: tuple[str, ...]


class UniversalQueryService:
    """编排万能查询协议、资质集合运算和锁班两步工作流。"""

    def __init__(self, client: UniversalQueryClient, roster: CrewRoster):
        self.client = client
        self.roster = roster

    def execute(self, text: str) -> UniversalQueryExecution:
        command = UniversalQueryParser.parse(text)
        parameters = dict(command.parameters)
        staff_name = ""
        if command.kind in {
            "flight_stats", "background", "technical_level", "operation_qualification", "lock_submit",
        }:
            staff_name = str(parameters.pop("staff_name"))
            staff_number = self.roster.resolve(staff_name)
            if command.kind == "lock_submit":
                parameters["staffnum"] = staff_number
            elif command.kind == "operation_qualification":
                parameters["empid"] = staff_number
            else:
                parameters["staffNum"] = staff_number

        caac_commands = {"caac_count", "caac_language", "caac_captain_route"}
        system_id = "caac-fsop" if command.kind in caac_commands else "flight-portal"
        self.client.require_session(system_id)
        notice = "CAAC凭据有效，正在查询。" if system_id == "caac-fsop" else "飞行门户凭据有效，正在查询。"

        if command.kind == "lock_types":
            reply = format_lock_options(self.client.options("lock-types"))
            return UniversalQueryExecution(notice, (reply,))
        if command.kind == "lock_submit":
            replies = self._execute_lock(parameters, staff_name)
            return UniversalQueryExecution(notice, replies)
        if command.kind == "qualification":
            reply = self._execute_qualification_expression(parameters)
        else:
            if command.kind in {"caac_language", "caac_captain_route"}:
                parameters = {"pilotname": str(parameters.pop("staff_name"))}
            operation, request_parameters = universal_operation(command.kind, parameters)
            result = self.client.execute(operation, request_parameters)
            reply = format_result(command.kind, result)
        return UniversalQueryExecution(notice, (reply,))

    def _execute_qualification_expression(self, parameters: Mapping[str, object]) -> str:
        expression = str(parameters.get("qualification_expression") or "")
        terms = parse_qualification_expression(expression)
        names: list[str] = []
        for index, (term, operator) in enumerate(terms):
            operation, request_parameters = universal_operation(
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

    def _execute_lock(self, parameters: Mapping[str, object], staff_name: str) -> tuple[str, ...]:
        options = self.client.options("lock-types")
        selected = find_lock_option(options, str(parameters["lock_label"]))
        if selected is None:
            return (
                "未找到锁班类型“{}”。\n\n{}".format(
                    parameters["lock_label"], format_lock_options(options)
                ),
            )
        start = str(parameters["start_date"])
        end = str(parameters["end_date"])
        request_parameters: dict[str, object] = {
            "staffnum": parameters["staffnum"],
            "lockType": str(selected.get("value") or ""),
            "lockTimeType": "1",
            "startDt": f"{start} 08:59",
            "endDt": f"{end} 19:59",
        }
        if parameters.get("lockRemark"):
            request_parameters["lockRemark"] = parameters["lockRemark"]
        submit_result = self.client.execute("lock-entry.submit", request_parameters)
        submit_reply = format_lock_result(
            submit_result,
            staff_name=staff_name,
            lock_label=str(parameters["lock_label"]),
            start_date=start,
            end_date=end,
        )
        if lock_submission_state(submit_result) != "pending":
            return (submit_reply,)

        remark = lock_result_remark(submit_result)
        approval_parameters = dict(request_parameters)
        if remark:
            approval_parameters["lockRemark"] = remark
        try:
            approval_result = self.client.execute("lock-entry.approve-pending", approval_parameters)
        except UniversalQueryError as exc:
            approval_reply = format_lock_approval_failure(str(exc), remark=remark)
        except Exception:
            approval_reply = format_lock_approval_failure(
                "万能查询服务暂时不可用，发送“菜单”查看所有功能。",
                remark=remark,
            )
        else:
            approval_reply = format_lock_approval_result(
                approval_result,
                staff_name=staff_name,
                lock_label=str(parameters["lock_label"]),
                start_date=start,
                end_date=end,
                remark=remark,
            )
        return submit_reply, approval_reply


def universal_operation(kind: str, parameters: Mapping[str, object]) -> tuple[str, dict[str, object]]:
    if kind == "flight_stats":
        return "flight-stats.query", dict(parameters)
    if kind == "background":
        return "personnel-info.basic", dict(parameters)
    if kind == "technical_level":
        return "personnel-info.technical", dict(parameters)
    if kind == "operation_qualification":
        return "personnel-info.operation", dict(parameters)
    if kind == "qualification":
        term = str(
            parameters.get("qualification_term")
            or parameters.get("operQualArray")
            or ""
        ).strip().upper()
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
    if kind == "caac_count":
        return "caac-pilot-export.pilot-list", {"page": 1, "rows": 1}
    if kind in {"caac_language", "caac_captain_route"}:
        pilot_name = str(parameters.get("pilotname") or "").strip()
        if not pilot_name:
            raise UniversalQueryError("CAAC 查询姓名不能为空。")
        return "caac-pilot-export.pilot-detail", {"pilotname": pilot_name}
    raise UniversalQueryError("不支持的万能查询类型。")


def find_lock_option(options: Iterable[Mapping[str, object]], label: str) -> Mapping[str, object] | None:
    target = str(label or "").strip()
    for option in options:
        names = {
            str(option.get("label") or "").strip(),
            str(option.get("displayLabel") or "").strip(),
            str(option.get("value") or "").strip(),
        }
        if target in names:
            return option
    return None


__all__ = [
    "UniversalQueryExecution",
    "UniversalQueryService",
    "find_lock_option",
    "universal_operation",
]
