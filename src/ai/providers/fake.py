from __future__ import annotations

from core.contracts import AIRequest, AIResponse


class FakeAIProvider:
    """Deterministic provider used by automated boundary tests."""

    name = "fake"

    def __init__(self, response: str | None = None, *, fail: Exception | None = None,
                 responses: tuple[AIResponse, ...] = ()):
        self.response = response
        self.fail = fail
        self.responses = list(responses)
        self.requests: list[AIRequest] = []

    def generate(self, request: AIRequest, *, timeout: float | None = None) -> AIResponse:
        self.requests.append(request)
        if self.fail:
            raise self.fail
        if self.responses:
            return self.responses.pop(0)
        return AIResponse(self.response if self.response is not None else f"收到：{request.prompt}", request.model or "fake-model", self.name)
