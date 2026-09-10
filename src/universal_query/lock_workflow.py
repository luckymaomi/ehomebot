"""锁班动态选项和提交、通过两步业务工作流。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from .client import UniversalQueryClient, UniversalQueryError
from .formatter import (
    format_lock_approval_failure,
    format_lock_approval_result,
    format_lock_options,
    format_lock_result,
    lock_result_remark,
    lock_submission_state,
)


class LockWorkflow:
    def __init__(self, client: UniversalQueryClient):
        self.client = client

    def execute(self, parameters: Mapping[str, object], staff_name: str) -> tuple[str, ...]:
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
        # 提交和通过仍是两个云端写步骤，但对话层只投递最有用的最终状态。
        # 通过失败文案已包含第一步待审批事实；成功文案只保留最终锁班结果。
        return (approval_reply,)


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


__all__ = ["LockWorkflow", "find_lock_option"]
