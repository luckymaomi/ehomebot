from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .catalog import DEFAULT_CATALOG, UniversalQueryCatalog
from .client import UniversalQueryClient, UniversalQueryError
from .contracts import PreparedLock
from .formatter import format_lock_options, format_lock_preview, format_result
from .lock_input import clean_lock_fragment, parse_lock_input
from .lock_types import extract_lock_type, resolve_lock_type
from .lock_workflow import LockWorkflow
from .parser import UniversalQueryParser
from .roster import CrewRoster


@dataclass(frozen=True, slots=True)
class UniversalQueryExecution:
    """业务层最终回复；消息投递由 Runtime 持有。"""

    replies: tuple[str, ...]
    prepared_lock: PreparedLock | None = None


class UniversalQueryService:
    """编排背景、OA 查询与锁班两步工作流。"""

    def __init__(
        self,
        client: UniversalQueryClient,
        roster: CrewRoster,
        catalog: UniversalQueryCatalog | None = None,
    ):
        self.client = client
        self.roster = roster
        self.catalog = catalog or DEFAULT_CATALOG
        self.lock = LockWorkflow(client)

    def execute(self, text: str, *, account_name: str = "", today: date | None = None) -> UniversalQueryExecution:
        command = UniversalQueryParser.parse(text)
        parameters = dict(command.parameters)
        if command.kind == "lock_prepare":
            cleaned = parse_lock_input(
                str(parameters["input"]), roster=self.roster,
                today=today or datetime.now(ZoneInfo("Asia/Shanghai")).date(),
            )
            self.client.require_session(self.catalog.system_id(command.kind))
            option, before, after = extract_lock_type(self.client.options("lock-types"), cleaned.type_label)
            if clean_lock_fragment(before):
                raise UniversalQueryError("有无法识别的锁班内容，请核对姓名、类型和日期；备注请用“备注：”标明。")
            remainder = clean_lock_fragment(after)
            if cleaned.remark and remainder:
                raise UniversalQueryError("有无法归属的内容，请把完整备注放在“备注：”后。")
            remark = cleaned.remark or remainder
            if len(remark) > 60:
                raise UniversalQueryError("锁班备注最多 60 个字符。")
            prepared = PreparedLock(
                cleaned.staff_name, cleaned.staff_number, str(option["value"]),
                str(option.get("label") or option.get("displayLabel") or option["value"]),
                cleaned.start_date, cleaned.end_date, remark,
            )
            return UniversalQueryExecution((format_lock_preview(prepared),), prepared)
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
        else:
            operation, request_parameters = self.catalog.request(command.kind, parameters)
            result = self.client.execute(operation, request_parameters)
            reply = format_result(command.kind, result, account_name=account_name)
            replies = (reply,)
        return UniversalQueryExecution(replies)

    def confirm_lock(self, prepared: PreparedLock, *, cancelled=None) -> UniversalQueryExecution:
        if self.roster.resolve(prepared.staff_name) != prepared.staff_number:
            raise UniversalQueryError("花名册中的员工号已变化，请重新发送锁班请求并核对预览。")
        self.client.require_session("flight-portal")
        option = resolve_lock_type(self.client.options("lock-types"), prepared.lock_code)
        label = str(option.get("label") or option.get("displayLabel") or option["value"])
        if label != prepared.lock_label:
            raise UniversalQueryError("云端锁班类型已变化，请重新发送锁班请求并核对预览。")
        try:
            replies = self.lock.execute(prepared, cancelled=cancelled)
        except Exception as exc:
            replies = (f"锁班结果未确认，请先核对门户记录，勿重复提交。原因：{exc}",)
        return UniversalQueryExecution(replies)


__all__ = [
    "UniversalQueryExecution",
    "UniversalQueryService",
]
