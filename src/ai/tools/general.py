from __future__ import annotations

import json
import subprocess
from pathlib import Path
from shutil import which

from ai.tools.registry import ToolDefinition, ToolInvocationContext, ToolResult


MAX_OUTPUT_CHARS = 32000


def definitions() -> tuple[ToolDefinition, ...]:
    return (
        ToolDefinition(
            "read",
            "按 UTF-8 读取文本文件的指定行范围。适合读取模型已经定位或明确需要检查的文件上下文；"
            "路径可以是绝对路径，也可以相对当前工作目录。",
            {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "minLength": 1},
                    "offset": {"type": "integer", "minimum": 0, "default": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 2000, "default": 200},
                },
                "required": ["path"],
                "additionalProperties": False,
            },
            _read,
            read_only=True,
            timeout_seconds=10.0,
        ),
        ToolDefinition(
            "bash",
            "在明确的工作目录中执行一条 PowerShell 命令并返回真实退出码、stdout 和 stderr。"
            "可用于搜索、检查或执行当前任务需要的命令。",
            {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "minLength": 1},
                    "cwd": {"type": "string", "minLength": 1},
                    "timeout_seconds": {"type": "number", "minimum": 0.1, "maximum": 120},
                },
                "required": ["command", "cwd"],
                "additionalProperties": False,
            },
            _bash,
            read_only=False,
            timeout_seconds=120.0,
        ),
    )


def _read(arguments: dict, context: ToolInvocationContext) -> ToolResult:
    path = _resolve(arguments["path"], context.cwd)
    if not path.is_file():
        raise ValueError(f"文件不存在或不是普通文件: {path}")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"文件不是有效 UTF-8 文本: {path}") from exc
    lines = text.splitlines()
    offset = int(arguments.get("offset", 0))
    limit = int(arguments.get("limit", 200))
    selected = lines[offset:offset + limit]
    payload = {
        "path": str(path),
        "offset": offset,
        "line_count": len(selected),
        "total_lines": len(lines),
        "has_more": offset + len(selected) < len(lines),
        "content": "\n".join(f"{offset + index + 1}: {line}" for index, line in enumerate(selected)),
    }
    return ToolResult(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _bash(arguments: dict, context: ToolInvocationContext) -> ToolResult:
    cwd = _resolve(arguments["cwd"], context.cwd)
    if not cwd.is_dir():
        raise ValueError(f"工作目录不存在: {cwd}")
    executable = which("pwsh") or which("powershell.exe") or which("powershell")
    if not executable:
        raise RuntimeError("未找到 PowerShell 可执行文件")
    timeout = min(float(arguments.get("timeout_seconds", context.timeout_seconds)), context.timeout_seconds)
    command = str(arguments["command"])
    utf8_command = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); " + command
    try:
        completed = subprocess.run(
            [executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", utf8_command],
            cwd=cwd,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError(f"PowerShell 命令超过 {timeout:g} 秒") from exc
    stdout, stdout_truncated = _bounded(completed.stdout)
    stderr, stderr_truncated = _bounded(completed.stderr)
    payload = {
        "cwd": str(cwd),
        "exit_code": completed.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "truncated": stdout_truncated or stderr_truncated,
    }
    return ToolResult(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def _resolve(value: str, cwd: Path) -> Path:
    path = Path(str(value)).expanduser()
    return (cwd / path).resolve() if not path.is_absolute() else path.resolve()


def _bounded(value: str) -> tuple[str, bool]:
    if len(value) <= MAX_OUTPUT_CHARS:
        return value, False
    return value[:MAX_OUTPUT_CHARS], True
