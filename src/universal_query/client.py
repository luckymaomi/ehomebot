from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .contracts import UniversalQueryResult


class UniversalQueryError(RuntimeError):
    pass


SERVICE_LABELS = {
    "flight-portal": "飞行门户",
    "caac-fsop": "CAAC",
    "oa": "OA",
    "soc": "SOC",
}


def service_label(system_id: str) -> str:
    return SERVICE_LABELS.get(str(system_id), str(system_id) or "查询服务")


class UniversalQueryClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 20.0,
        poll_seconds: float = 0.5,
        poll_timeout_seconds: float = 120.0,
        opener=urlopen,
    ):
        self.base_url = str(base_url or "").rstrip("/")
        self.timeout_seconds = max(0.1, float(timeout_seconds))
        self.poll_seconds = max(0.05, float(poll_seconds))
        self.poll_timeout_seconds = max(1.0, float(poll_timeout_seconds))
        self._opener = opener

    def options(self, source: str) -> list[dict[str, Any]]:
        payload = self._request("GET", f"/options/{source}")
        options = payload.get("options")
        if not isinstance(options, list):
            raise UniversalQueryError("万能查询返回的动态选项格式无效。")
        return [item for item in options if isinstance(item, dict)]

    def require_session(self, system_id: str) -> dict[str, Any]:
        """确认会话可用，并返回云端提供的安全身份快照。

        csn2api 的会话响应只暴露脱敏状态和 ``identity``，不会包含 Cookie。
        调用方可以用身份快照说明实际由哪个门户账号执行了查询；身份缺失
        时仍按服务名提示，不把账号标识或凭据拼入消息。
        """
        payload = self._request("GET", "/sessions")
        sessions = payload.get("sessions")
        sessions = sessions if isinstance(sessions, dict) else {}
        session = sessions.get(system_id)
        session = session if isinstance(session, dict) else {}
        if session.get("ready") is not True:
            raise UniversalQueryError(f"{service_label(system_id)}凭据无效，请先在 csn2api 中重新载入。")
        # /sessions 是 csn2api 的脱敏边界；只投影会话状态和身份，不让
        # 未来新增的私有字段意外进入 Runtime。
        safe: dict[str, Any] = {
            "ready": True,
            "systemId": str(session.get("systemId") or system_id),
        }
        identity = session.get("identity")
        if isinstance(identity, Mapping):
            safe["identity"] = dict(identity)
        for key in ("cookieNames", "cookieCount", "keepAlive"):
            if key in session:
                safe[key] = session[key]
        return safe

    def execute(self, operation: str, parameters: Mapping[str, Any] | None = None) -> UniversalQueryResult:
        payload = self._request(
            "POST",
            "/executions",
            {"operation": operation, "parameters": dict(parameters or {})},
        )
        return self._resolve(operation, payload)

    def _resolve(self, operation: str, payload: dict[str, Any]) -> UniversalQueryResult:
        state = str(payload.get("state") or "")
        if payload.get("ok") is not True:
            raise UniversalQueryError(_error_message(payload))
        if state == "running":
            run_id = str(payload.get("runId") or "")
            if not run_id:
                raise UniversalQueryError("万能查询任务缺少 runId。")
            deadline = time.monotonic() + self.poll_timeout_seconds
            while time.monotonic() < deadline:
                time.sleep(self.poll_seconds)
                current = self._request("GET", f"/executions/{run_id}")
                if current.get("state") == "completed":
                    payload = current
                    break
                if current.get("state") == "failed" or current.get("ok") is False:
                    raise UniversalQueryError(_error_message(current))
            else:
                raise UniversalQueryError("万能查询任务超时，请稍后重试。")
        if payload.get("state") != "completed":
            raise UniversalQueryError("万能查询未返回完成结果。")
        return UniversalQueryResult(operation, payload)

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.base_url:
            raise UniversalQueryError("未配置万能查询服务地址。")
        body = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        request = Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with self._opener(request, timeout=self.timeout_seconds) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as error:
            raise UniversalQueryError("万能查询服务暂时不可用，发送“菜单”查看所有功能。") from error
        except (URLError, OSError, TimeoutError) as error:
            raise UniversalQueryError("万能查询服务暂时不可用，发送“菜单”查看所有功能。") from error
        try:
            value = json.loads(raw)
        except (TypeError, ValueError) as error:
            raise UniversalQueryError("万能查询服务暂时不可用，发送“菜单”查看所有功能。") from error
        if not isinstance(value, dict):
            raise UniversalQueryError("万能查询服务暂时不可用，发送“菜单”查看所有功能。")
        return value

def _error_message(payload: dict[str, Any]) -> str:
    error = payload.get("error")
    if isinstance(error, dict) and str(error.get("message") or "").strip():
        return str(error["message"])
    return "万能查询执行失败。"
