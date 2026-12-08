"""锁班动态选项和提交、通过两步业务工作流。"""

from __future__ import annotations

from .client import UniversalQueryClient, UniversalQueryError
from .contracts import PreparedLock
from .formatter import (
    format_lock_approval_failure,
    format_lock_approval_result,
    format_lock_result,
    lock_result_remark,
    lock_submission_state,
)


class LockWorkflow:
    def __init__(self, client: UniversalQueryClient):
        self.client = client

    def execute(self, request: PreparedLock, *, cancelled=None) -> tuple[str, ...]:
        if cancelled is not None and cancelled():
            return ("锁班已取消，尚未提交。",)
        start, end = request.start_date, request.end_date
        request_parameters: dict[str, object] = {
            "staffnum": request.staff_number,
            "lockType": request.lock_code,
            "lockTimeType": "1",
            "startDt": f"{start} 08:59",
            "endDt": f"{end} 19:59",
        }
        if request.remark:
            request_parameters["lockRemark"] = request.remark

        submit_result = self.client.execute("lock-entry.submit", request_parameters)
        submit_reply = format_lock_result(
            submit_result,
            staff_name=request.staff_name,
            lock_label=request.lock_label,
            start_date=start,
            end_date=end,
        )
        if lock_submission_state(submit_result) != "pending":
            return (submit_reply,)

        remark = lock_result_remark(submit_result)
        if cancelled is not None and cancelled():
            return (format_lock_approval_failure("操作已停止，未继续执行通过。", remark=remark),)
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
                staff_name=request.staff_name,
                lock_label=request.lock_label,
                start_date=start,
                end_date=end,
                remark=remark,
            )
        # 提交和通过仍是两个云端写步骤，但对话层只投递最有用的最终状态。
        # 通过失败文案已包含第一步待审批事实；成功文案只保留最终锁班结果。
        return (approval_reply,)


__all__ = ["LockWorkflow"]
