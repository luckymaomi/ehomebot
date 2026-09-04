from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class Capability(Protocol):
    name: str


@dataclass
class CapabilityRegistry:
    _items: dict[str, Capability] | None = None

    def __post_init__(self):
        if self._items is None:
            self._items = {}

    def register(self, capability: Capability) -> None:
        self._items[capability.name] = capability

    def get(self, name: str) -> Capability | None:
        return self._items.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._items))
