from __future__ import annotations

from typing import Protocol


class ContentProvider(Protocol):
    def fetch(self) -> str: ...


class ContentProviderError(RuntimeError):
    """A content source could not return a valid user-facing message."""
