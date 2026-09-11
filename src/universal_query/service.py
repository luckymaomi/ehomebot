from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .catalog import DEFAULT_CATALOG, UniversalQueryCatalog, universal_operation
from .client import UniversalQueryClient, service_label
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

    def execute(self, text: str) -> UniversalQueryExecution:
        command = UniversalQueryParser.parse(text)
        parameters = dict(command.parameters)
        staff_name = ""
        if self.catalog.needs_roster(command.kind):
            staff_name = str(parameters.pop("staff_name"))
            staff_number = self.roster.resolve(staff_name)
            parameters = self.catalog.inject_staff_number(command.kind, parameters, staff_number)

        system_id = self.catalog.system_id(command.kind)
        session = self.client.require_session(system_id)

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
        else:
            operation, request_parameters = self.catalog.request(command.kind, parameters)
            result = self.client.execute(operation, request_parameters)
            reply = format_result(command.kind, result)
            replies = (reply,)
        return UniversalQueryExecution(_append_operator(replies, system_id, session))


__all__ = [
    "UniversalQueryExecution",
    "UniversalQueryService",
    "find_lock_option",
    "universal_operation",
]


def _operator_annotation(system_id: str, session: object = None) -> str:
    """从脱敏会话快照取得展示用的服务和操作者。"""

    identity = session.get("identity") if isinstance(session, Mapping) else None
    name = identity.get("name") if isinstance(identity, Mapping) else None
    name = " ".join(str(name or "").split())
    return f"{service_label(system_id)}操作者：{name}" if name else ""


def _append_operator(replies: tuple[str, ...], system_id: str, session: object = None) -> tuple[str, ...]:
    annotation = _operator_annotation(system_id, session)
    if not annotation or not replies:
        return replies
    return (*replies[:-1], f"{replies[-1]}（{annotation}）")
