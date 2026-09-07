from __future__ import annotations

from ai.contracts import ProviderRequest, ProviderResponse


class FakeAIProvider:
    name = "fake"

    def __init__(
        self,
        response: str | None = None,
        *,
        fail: Exception | None = None,
        responses: tuple[ProviderResponse, ...] = (),
    ):
        self.response = response
        self.fail = fail
        self.responses = list(responses)
        self.requests: list[ProviderRequest] = []

    def complete(self, request: ProviderRequest, *, timeout: float | None = None) -> ProviderResponse:
        self.requests.append(request)
        if self.fail:
            raise self.fail
        if self.responses:
            return self.responses.pop(0)
        latest_user = next(
            (message.content for message in reversed(request.messages) if message.role == "user"),
            "",
        )
        return ProviderResponse(
            self.response if self.response is not None else f"收到：{latest_user}",
            request.model or "fake-model",
            self.name,
        )

    def health_check(self, *, timeout: float | None = None) -> None:
        if self.fail:
            raise self.fail
