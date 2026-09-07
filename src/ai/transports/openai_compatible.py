from __future__ import annotations

import json
import urllib.error
import urllib.request

from ai.contracts import AgentMessage, ProviderRequest, ProviderResponse, ToolCall
from ai.models.catalog import ModelDefinition
from core.errors import AIError


class OpenAICompatibleAdapter:
    def __init__(self, definition: ModelDefinition):
        self.definition = definition
        self.name = definition.provider

    def complete(self, request: ProviderRequest, *, timeout: float | None = None) -> ProviderResponse:
        if not self.definition.api_key:
            raise AIError("missing_api_key", f"Provider {self.name} 未设置 API Key")
        system_prompt = request.system_layers.render()
        body_payload = {
            "model": request.model,
            "messages": [
                *([{"role": "system", "content": system_prompt}] if system_prompt else []),
                *(_wire_message(message) for message in request.messages),
            ],
            "tools": list(request.tools),
            "tool_choice": request.tool_choice,
            "max_tokens": request.max_output_tokens,
        }
        body = json.dumps(body_payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        wire_request = urllib.request.Request(
            self.definition.endpoint,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.definition.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                wire_request,
                timeout=timeout or self.definition.timeout,
            ) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            diagnostic = _http_diagnostic(exc)
            raise AIError(
                "provider_auth" if exc.code in {401, 403} else "provider_http",
                f"Provider {self.name} HTTP {exc.code}: {diagnostic}",
                retryable=exc.code == 429 or exc.code >= 500,
            ) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise AIError(
                "provider_timeout",
                f"Provider {self.name} 网络请求失败：{exc}",
                retryable=True,
            ) from exc
        except (ValueError, UnicodeDecodeError) as exc:
            raise AIError("provider_response", f"Provider {self.name} 响应不是有效 JSON") from exc

        try:
            message = payload["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise AIError("provider_response", f"Provider {self.name} 未返回 assistant 消息") from exc
        if not isinstance(message, dict):
            raise AIError("provider_response", f"Provider {self.name} assistant 消息格式无效")
        content = message.get("content") or ""
        if isinstance(content, list):
            content = "".join(
                str(item.get("text", ""))
                for item in content
                if isinstance(item, dict)
            )
        calls = tuple(_tool_call(item) for item in (message.get("tool_calls") or ()))
        return ProviderResponse(
            str(content).strip(),
            str(payload.get("model") or request.model),
            self.name,
            calls,
            str(message.get("reasoning_content") or ""),
            _message_metadata(message),
            payload.get("usage") if isinstance(payload.get("usage"), dict) else {},
        )

    def health_check(self, *, timeout: float | None = None) -> None:
        if not self.definition.api_key:
            raise AIError("missing_api_key", f"Provider {self.name} 未设置 API Key")
        endpoint = self.definition.endpoint.rstrip("/")
        suffix = "/chat/completions"
        endpoint = endpoint[: -len(suffix)] + "/models" if endpoint.endswith(suffix) else endpoint + "/models"
        request = urllib.request.Request(
            endpoint,
            headers={"Authorization": f"Bearer {self.definition.api_key}"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.definition.timeout):
                return None
        except urllib.error.HTTPError as exc:
            diagnostic = _http_diagnostic(exc)
            raise AIError(
                "provider_auth" if exc.code in {401, 403} else "provider_health",
                f"Provider {self.name} 健康检查 HTTP {exc.code}: {diagnostic}",
                retryable=exc.code == 429 or exc.code >= 500,
            ) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise AIError(
                "provider_health",
                f"Provider {self.name} 健康检查失败：{exc}",
                retryable=True,
            ) from exc


def _wire_message(message: AgentMessage) -> dict[str, object]:
    if message.role == "tool":
        return {
            "role": "tool",
            "tool_call_id": message.tool_call_id,
            "content": message.content,
        }
    if message.role == "assistant" and message.tool_calls:
        wire: dict[str, object] = {
            "role": "assistant",
            "content": message.content or None,
            "tool_calls": [_wire_tool_call(call) for call in message.tool_calls],
        }
    else:
        wire = {"role": message.role, "content": message.content}
    if message.role == "assistant" and message.reasoning_content:
        wire["reasoning_content"] = message.reasoning_content
    wire.update(dict(message.provider_metadata))
    return wire


def _wire_tool_call(call: ToolCall) -> dict[str, object]:
    wire = {
        "id": call.call_id,
        "type": "function",
        "function": {"name": call.name, "arguments": call.arguments},
    }
    wire.update(dict(call.provider_metadata))
    return wire


def _tool_call(value: object) -> ToolCall:
    if not isinstance(value, dict):
        raise AIError("provider_response", "Provider tool call 不是对象")
    function = value.get("function")
    if not isinstance(function, dict):
        raise AIError("provider_response", "Provider tool call 缺少 function")
    call_id = str(value.get("id") or "").strip()
    name = str(function.get("name") or "").strip()
    if not call_id or not name:
        raise AIError("provider_response", "Provider tool call 缺少 id 或 name")
    arguments = function.get("arguments", "{}")
    if isinstance(arguments, dict):
        arguments = json.dumps(arguments, ensure_ascii=False, separators=(",", ":"))
    metadata = {
        key: item
        for key, item in value.items()
        if key not in {"id", "type", "function"}
    }
    return ToolCall(call_id, name, str(arguments), metadata)


def _message_metadata(message: dict[str, object]) -> dict[str, object]:
    return {
        key: value
        for key, value in message.items()
        if key not in {"role", "content", "tool_calls", "reasoning_content"}
    }


def _http_diagnostic(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read(2048).decode("utf-8", errors="replace")
    except Exception:
        body = ""
    normalized = " ".join(body.split())
    return normalized[:1000] or str(exc.reason or "请求失败")
