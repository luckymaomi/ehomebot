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

    def execute(self, operation: str, parameters: Mapping[str, Any] | None = None) -> UniversalQueryResult:
        payload = self._request(
            "POST",
            "/executions",
            {"operation": operation, "parameters": dict(parameters or {})},
        )
        return self._resolve(operation, payload)

    def execute_all(self, operation: str, parameters: Mapping[str, Any] | None = None) -> UniversalQueryResult:
        """读取分页资质结果，其他操作保持万能查询原始结果。"""
        params = dict(parameters or {})
        first = self.execute(operation, params)
        if operation != "qualification-roster.query":
            return first
        merged = self._merge_qualification_pages(first)
        total = _integer(merged.result.get("summary", {}).get("total"))
        table = _first_table(merged.result)
        rows = list(table.get("rows") or []) if table else []
        page = _integer(params.get("page")) or 1
        while total > len(rows) and rows and page < 1000:
            page += 1
            next_result = self.execute(operation, {**params, "page": page})
            next_table = _first_table(next_result.result)
            next_rows = list(next_table.get("rows") or []) if next_table else []
            if not next_rows:
                break
            rows.extend(next_rows)
            merged = self._replace_rows(merged, rows, total)
            if len(next_rows) == 0:
                break
        return merged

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
            raise UniversalQueryError(f"万能查询服务 HTTP {error.code}。") from error
        except (URLError, OSError, TimeoutError) as error:
            raise UniversalQueryError("万能查询服务暂时不可用，请确认 csn2api 已启动。") from error
        try:
            value = json.loads(raw)
        except (TypeError, ValueError) as error:
            raise UniversalQueryError("万能查询服务返回了无效 JSON。") from error
        if not isinstance(value, dict):
            raise UniversalQueryError("万能查询服务返回格式无效。")
        return value

    @staticmethod
    def _merge_qualification_pages(result: UniversalQueryResult) -> UniversalQueryResult:
        table = _first_table(result.result)
        if table is None:
            return result
        summary = dict(result.result.get("summary") or {})
        summary["currentPageRows"] = len(table.get("rows") or [])
        return UniversalQueryClient._replace_rows(result, list(table.get("rows") or []), _integer(summary.get("total")), summary=summary)

    @staticmethod
    def _replace_rows(result: UniversalQueryResult, rows: list[Any], total: int, *, summary: dict[str, Any] | None = None) -> UniversalQueryResult:
        result_block = dict(result.result)
        tables = list(result_block.get("tables") or [])
        if tables and isinstance(tables[0], dict):
            tables[0] = {**tables[0], "rows": rows}
        result_block["tables"] = tables
        result_block["summary"] = {**dict(result_block.get("summary") or {}), **(summary or {}), "total": total, "currentPageRows": len(rows)}
        payload = {**result.payload, "result": result_block}
        return UniversalQueryResult(result.operation, payload)


def _first_table(result: dict[str, Any]) -> dict[str, Any] | None:
    tables = result.get("tables")
    return tables[0] if isinstance(tables, list) and tables and isinstance(tables[0], dict) else None


def _integer(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _error_message(payload: dict[str, Any]) -> str:
    error = payload.get("error")
    if isinstance(error, dict) and str(error.get("message") or "").strip():
        return str(error["message"])
    return "万能查询执行失败。"
