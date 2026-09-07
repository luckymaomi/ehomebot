from __future__ import annotations

from dataclasses import dataclass
from zoneinfo import ZoneInfo


LOCAL_ZONE = ZoneInfo("Asia/Shanghai")


@dataclass(frozen=True, slots=True)
class ConversationRef:
    conversation_type: str
    conversation_id: str
    conversation_title: str
    identity_hint: str = ""
    role_id: int = 0
    role_type: int = 0

    def __post_init__(self) -> None:
        if self.conversation_type not in {"personal", "group"}:
            raise ValueError("会话类型无效")
        if not str(self.conversation_id):
            raise ValueError("会话 ID 不能为空")

    @property
    def key(self) -> tuple[str, str]:
        return self.conversation_type, str(self.conversation_id)
