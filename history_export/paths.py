"""独立历史入口的路径与默认文件名约定。"""

from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path

_QUOTE_CHARS = {'"', "'", "`"}


def default_session_workbook_path(directory: Path | None = None) -> Path:
    """生成带日期、时刻与 12 位唯一后缀的会话目录 Excel 路径。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    unique = uuid.uuid4().hex[:12]
    root = Path(directory) if directory is not None else Path.cwd()
    return root / f"会话目录-{stamp}-{unique}.xlsx"


def parse_user_path(value: str) -> Path:
    """解析交互输入的路径，剥掉成对引号/反引号与首尾空白。

    接受文件路径；若输入落在已存在目录上则拒绝，避免在多名 xlsx 下误猜。
    """
    text = str(value).strip()
    if not text:
        raise ValueError("路径不能为空")
    while len(text) >= 2 and text[0] == text[-1] and text[0] in _QUOTE_CHARS:
        text = text[1:-1].strip()
    if not text:
        raise ValueError("路径不能为空")
    path = Path(text)
    if path.exists() and path.is_dir():
        raise ValueError(f"请提供会话目录 Excel 文件路径，而不是目录：{path}")
    return path
