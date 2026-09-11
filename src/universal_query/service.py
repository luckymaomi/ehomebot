from __future__ import annotations

from dataclasses import dataclass

from .catalog import DEFAULT_CATALOG, UniversalQueryCatalog, universal_operation
from .client import UniversalQueryClient, UniversalQueryError
from .formatter import format_lock_options, format_result
from .flight_workflow import FlightCountWorkflow
from .lock_workflow import LockWorkflow, find_lock_option
from .parser import UniversalQueryParser
from .qualification_workflow import QualificationWorkflow
from .roster import CrewRoster


@dataclass(frozen=True, slots=True)
class UniversalQueryExecution:
    """业务层最终回复；消息投递由 Runtime 持有。"""

    replies: tuple[str, ...]


class UniversalQueryService:
    """编排万能查询协议、资质集合运算和锁班两步工作流。"""

    def __init__(
        self,
        client: UniversalQueryClient,
        roster: CrewRoster,
        catalog: UniversalQueryCatalog | None = None,
    ):
        self.client = client
        self.roster = roster
        self.catalog = catalog or DEFAULT_CATALOG
        self.qualification = QualificationWorkflow(client, self.catalog)
        self.lock = LockWorkflow(client)
        self.flight_count = FlightCountWorkflow(client, self.catalog)

    def execute(self, text: str, *, account_name: str = "") -> UniversalQueryExecution:
        command = UniversalQueryParser.parse(text)
        parameters = dict(command.parameters)
        if command.kind == "caac_emergency":
            pilot_name = str(account_name or "").strip()
            if not pilot_name:
                raise UniversalQueryError("当前账号名称不可用，无法查询 CAAC 应急生存记录。")
            parameters["pilotname"] = pilot_name
        staff_name = ""
        if self.catalog.needs_roster(command.kind):
            staff_name = str(parameters.pop("staff_name"))
            staff_number = self.roster.resolve(staff_name)
            parameters = self.catalog.inject_staff_number(command.kind, parameters, staff_number)

        system_id = self.catalog.system_id(command.kind)
        self.client.require_session(system_id)

        if command.kind == "lock_types":
            reply = format_lock_options(self.client.options("lock-types"))
            replies = (reply,)
        elif command.kind == "lock_submit":
            replies = self.lock.execute(parameters, staff_name)
        elif command.kind == "qualification":
            reply = self.qualification.execute(parameters)
            replies = (reply,)
        elif command.kind == "flight_count":
            replies = (self.flight_count.execute(parameters, staff_name),)
        elif command.kind == "oa_read":
            operation, request_parameters = self.catalog.request(command.kind, parameters)
            result = self.client.execute(operation, request_parameters)
            replies = (format_result(command.kind, result, account_name=account_name),)
        else:
            operation, request_parameters = self.catalog.request(command.kind, parameters)
            result = self.client.execute(operation, request_parameters)
            reply = format_result(command.kind, result, account_name=account_name)
            replies = (reply,)
        return UniversalQueryExecution(replies)


__all__ = [
    "UniversalQueryExecution",
    "UniversalQueryService",
    "find_lock_option",
    "universal_operation",
]
