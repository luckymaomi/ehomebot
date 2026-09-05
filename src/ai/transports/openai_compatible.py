from __future__ import annotations

import json
import urllib.error
import urllib.request

from core.contracts import AIRequest, AIResponse, Attachment, ToolCall
from core.errors import AIError, UnsupportedAttachmentError
from ai.models.catalog import ModelDefinition
from ai.prompt.builder import PromptBuilder


def content_parts(text: str, attachments: tuple[Attachment, ...]):
    parts = [{"type": "text", "text": text}]
    for attachment in attachments:
        if attachment.kind not in {"image", "file"}:
            raise UnsupportedAttachmentError(f"不支持附件类型：{attachment.kind}")
        if attachment.kind == "image":
            parts.append({"type": "image_url", "image_url": {"url": attachment.uri}})
        else:
            parts.append({"type": "text", "text": f"文件：{attachment.name or attachment.uri}"})
    return text if not attachments else parts


class OpenAICompatibleTransport:
    def __init__(self, definition: ModelDefinition, prompts: PromptBuilder):
        self.definition, self.prompts = definition, prompts
        self.name = definition.provider

    def generate(self, request: AIRequest, *, timeout: float | None = None) -> AIResponse:
        if not self.definition.api_key:
            raise AIError("missing_api_key", f"Provider {self.name} 未设置 API Key")
        system = self.prompts.system(request.purpose)
        if request.skill_index:
            names = ", ".join(f"{item['name']}: {item['description']}" for item in request.skill_index)
            system = f"{system}\n可用 Skill：{names}"
        messages = [{"role": "system", "content": system}]
        messages.extend({"role": item.role, "content": content_parts(item.text, item.attachments)} for item in request.history)
        messages.append({"role": "user", "content": content_parts(request.prompt, request.attachments)})
        for exchange in request.tool_replay:
            messages.append({
                "role": "assistant",
                "content": exchange.assistant_text or None,
                "tool_calls": [
                    {
                        "id": call.call_id,
                        "type": "function",
                        "function": {"name": call.name, "arguments": call.arguments},
                    }
                    for call in exchange.calls
                ],
            })
            messages.extend({"role": "tool", "tool_call_id": trace.call_id, "content": trace.output} for trace in exchange.results)
        body_payload = {
            "model": self.definition.model,
            "messages": messages,
            "temperature": 0.7,
            "max_tokens": self.definition.max_output_tokens,
        }
        if request.tools:
            body_payload["tools"] = list(request.tools)
            body_payload["tool_choice"] = "auto"
        body = json.dumps(body_payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.definition.endpoint, data=body, headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.definition.api_key}"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.definition.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise AIError("provider_http", f"AI 服务 HTTP {exc.code}", retryable=exc.code == 429 or exc.code >= 500) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise AIError("provider_timeout", "AI 服务网络请求失败", retryable=True) from exc
        except (ValueError, UnicodeDecodeError) as exc:
            raise AIError("provider_response", "AI 服务响应格式无效") from exc
        try:
            message = payload["choices"][0]["message"]
            content = message.get("content") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise AIError("provider_response", "AI 服务未返回消息") from exc
        if isinstance(content, list):
            content = "".join(str(item.get("text", "")) for item in content if isinstance(item, dict))
        tool_calls = []
        for item in message.get("tool_calls") or []:
            if not isinstance(item, dict):
                continue
            function = item.get("function") or {}
            if not isinstance(function, dict) or not function.get("name"):
                continue
            arguments = function.get("arguments", "{}")
            if isinstance(arguments, dict):
                arguments = json.dumps(arguments, ensure_ascii=False)
            tool_calls.append(ToolCall(str(item.get("id") or f"tool-{len(tool_calls)}"), str(function["name"]), str(arguments)))
        return AIResponse(str(content).strip(), self.definition.model, self.name, usage=payload.get("usage") or {}, tool_calls=tuple(tool_calls))

    def health_check(self, *, timeout: float | None = None) -> None:
        """Check endpoint reachability with an authenticated HEAD request.

        HEAD carries the configured key but does not create a chat completion,
        so startup validation does not consume model usage. A 405 response is
        accepted because some compatible gateways expose the endpoint only for
        POST while still proving that the URL is reachable.
        """
        if not self.definition.api_key:
            raise AIError("missing_api_key", f"Provider {self.name} 未设置 API Key")
        request = urllib.request.Request(
            self.definition.endpoint,
            headers={"Authorization": f"Bearer {self.definition.api_key}"},
            method="HEAD",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.definition.timeout):
                return None
        except urllib.error.HTTPError as exc:
            if exc.code == 405:
                return None
            if exc.code in {401, 403}:
                raise AIError("provider_auth", f"AI 服务认证失败（HTTP {exc.code}）") from exc
            raise AIError(
                "provider_http",
                f"AI 服务端点检查失败（HTTP {exc.code}）",
                retryable=exc.code == 429 or exc.code >= 500,
            ) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise AIError("provider_timeout", "AI 服务端点不可达", retryable=True) from exc
