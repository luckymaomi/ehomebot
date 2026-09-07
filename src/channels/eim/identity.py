from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class EimIdentity:
    workspace_id: str
    protocol_user_id: str
    display_name: str

    def __post_init__(self) -> None:
        if not self.workspace_id.strip():
            raise ValueError("workspace_id must not be empty")
        if not self.protocol_user_id.strip():
            raise ValueError("protocol_user_id must not be empty")
