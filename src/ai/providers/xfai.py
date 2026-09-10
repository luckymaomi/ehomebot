from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from ai.contracts import AgentMessage, ProviderRequest, ProviderResponse
from ai.models.catalog import ModelDefinition
from core.errors import AIError


class XfaiProvider:
    """Adapter for PearAPI's iFlytek Spark Lite GET endpoint."""

    def __init__(self, definition: ModelDefinition):
        self.definition = definition
        self.name = definition.provider

    def complete(self, request: ProviderRequest, *, timeout: float | None = None) -> ProviderResponse:
        if not any(item.role == "user" and item.content.strip() for item in request.messages):
            raise AIError("provider_request", "xfai 请求缺少用户消息", retryable=False)
        message = self._render_message(request)
        try:
            payload = self._get_payload(message, timeout=timeout)
        except urllib.error.HTTPError as exc:
            raise AIError(
                "provider_http",
                f"Provider {self.name} HTTP {exc.code}",
                retryable=exc.code == 429 or exc.code >= 500,
            ) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise AIError("provider_timeout", f"Provider {self.name} 网络请求失败：{exc}", retryable=True) from exc
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AIError("provider_response", f"Provider {self.name} 响应不是有效 JSON") from exc

        if not isinstance(payload, dict) or self._code(payload.get("code")) != 200:
            detail = str(payload.get("msg") if isinstance(payload, dict) else "响应格式无效").strip()
            raise AIError("provider_response", f"Provider {self.name} 请求失败：{detail or '响应格式无效'}")
        data = payload.get("data")
        answer = data.get("answer") if isinstance(data, dict) else None
        if not str(answer or "").strip():
            raise AIError("provider_response", f"Provider {self.name} 未返回 answer")
        model = data.get("model") if isinstance(data, dict) else None
        usage = self._usage(data)
        return ProviderResponse(str(answer).strip(), str(model or request.model), self.name, usage=usage)

    def health_check(self, *, timeout: float | None = None) -> None:
        try:
            payload = self._get_payload(timeout=timeout)
        except urllib.error.HTTPError as exc:
            raise AIError("provider_health", f"Provider {self.name} 健康检查 HTTP {exc.code}", retryable=exc.code >= 500) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise AIError("provider_timeout", f"Provider {self.name} 网络请求失败：{exc}", retryable=True) from exc
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AIError("provider_health", f"Provider {self.name} 健康检查响应不是有效 JSON") from exc
        if not isinstance(payload, dict) or self._code(payload.get("code")) != 203:
            raise AIError("provider_health", f"Provider {self.name} 健康检查响应异常")

    def _get_payload(self, message: str = "", *, timeout: float | None = None) -> object:
        endpoint = self.definition.endpoint
        url = f"{endpoint}?{urllib.parse.urlencode({'message': message})}" if message else endpoint
        wire_request = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
        with urllib.request.urlopen(wire_request, timeout=timeout or self.definition.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    @staticmethod
    def _render_message(request: ProviderRequest) -> str:
        sections: list[str] = []
        system = request.system_layers.render().strip()
        if system:
            sections.append(f"[系统指令]\n{system}")
        if request.tools:
            sections.append("[运行时能力]\n当前模型接口不支持函数调用；只能基于已有上下文直接回答。")
        for item in request.messages:
            rendered = XfaiProvider._render_transcript_message(item)
            if rendered:
                sections.append(rendered)
        return "\n\n".join(sections).strip()

    @staticmethod
    def _render_transcript_message(message: AgentMessage) -> str:
        content = message.content.strip()
        if message.role == "user":
            return f"[用户]\n{content}" if content else ""
        if message.role == "assistant":
            return f"[助手]\n{content}" if content else ""
        name = message.tool_name.strip() or "工具"
        return f"[工具结果：{name}]\n{content}" if content else ""

    @staticmethod
    def _usage(data: object) -> dict[str, int]:
        if not isinstance(data, dict) or data.get("total_tokens") is None:
            return {}
        try:
            return {"total_tokens": int(data["total_tokens"])}
        except (TypeError, ValueError):
            return {}

    @staticmethod
    def _code(value: object) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
