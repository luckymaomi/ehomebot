from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class UniversalQueryCommand:
    kind: str
    parameters: dict[str, Any]
    display: str = ""


@dataclass(frozen=True, slots=True)
class UniversalQueryResult:
    operation: str
    payload: dict[str, Any]

    @property
    def result(self) -> dict[str, Any]:
        value = self.payload.get("result")
        return value if isinstance(value, dict) else {}
