from __future__ import annotations

from collections.abc import Iterable

from core.contracts import RuntimeEvent, RuntimeEventSink


class RuntimeEventHub:
    """Fan-out for one canonical event stream and independent projections."""

    def __init__(self, sinks: Iterable[RuntimeEventSink] = ()):
        self._sinks = tuple(sinks)

    def publish(self, event: RuntimeEvent) -> None:
        for sink in self._sinks:
            try:
                sink.publish(event)
            except Exception:
                continue
