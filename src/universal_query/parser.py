from __future__ import annotations

import re

from .contracts import UniversalQueryCommand
from .lock_input import lock_body


class UniversalQueryParseError(ValueError):
    pass


class UniversalQueryParser:
    _BACKGROUND = re.compile(r"^查\s+背景\s+(\S+)$", re.IGNORECASE)
    _OA_READ = re.compile(r"^OA\s+已阅\s*(\d+)\s*条$", re.IGNORECASE)

    @classmethod
    def is_candidate(cls, text: str) -> bool:
        value = " ".join(str(text or "").strip().split())
        return (
            lock_body(value) is not None
            or value == "查 背景"
            or value.startswith("查 背景 ")
            or value.casefold() in {"查 我的oa", "oa 全部已阅"}
            or value.upper().startswith("OA 已阅")
        )

    @classmethod
    def parse(cls, text: str) -> UniversalQueryCommand:
        raw = str(text or "").strip()
        body = lock_body(raw)
        if body is not None:
            return UniversalQueryCommand("lock_prepare", {"input": body}) if body else UniversalQueryCommand("lock_types", {})
        value = " ".join(raw.split())
        if value.casefold() == "查 我的oa":
            return UniversalQueryCommand("oa_count", {})
        if value.casefold() == "oa 全部已阅":
            return UniversalQueryCommand("oa_read", {"count": 999999})
        match = cls._OA_READ.fullmatch(value)
        if match:
            count = int(match.group(1))
            if count < 1:
                raise UniversalQueryParseError("已阅数量必须是正整数。")
            return UniversalQueryCommand("oa_read", {"count": count})
        match = cls._BACKGROUND.fullmatch(value)
        if match:
            return UniversalQueryCommand("background", {"staff_name": match.group(1)})
        raise UniversalQueryParseError(
            "命令格式不正确。示例：查 背景 姓名；查 我的OA；OA 已阅X条；OA 全部已阅；"
            "锁班；锁 姓名 公休 12/7-12/9 [备注：内容]（姓名、类型、日期顺序不限），核对预览后回复“确认”。"
        )
