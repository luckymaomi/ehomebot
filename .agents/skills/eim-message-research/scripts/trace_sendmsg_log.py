"""提取 eIM buildSendMsgReq 调用点之前的日志上下文，不在标准输出暴露消息正文。"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path


DEFAULT_LOG = Path.home() / "AppData" / "Local" / "Csair" / "eIM" / "log"
FUNCTION = re.compile(r"\[([^\[\]]+::[^\[\]]+):\d+\]")
MODULE = re.compile(r"\b(eIMCore|eIMUIForms|CefView)\b", re.IGNORECASE)
PARAMETER = re.compile(r"(?:\{[^{}]{2,}\}|\[[^\[\]]{2,}\]|\b\w+\s*=\s*[^,\s]+)")


def _default_path() -> Path:
    return DEFAULT_LOG / f"{datetime.now():%Y%m%d}.log"


def _nearest_evidence(lines: list[str]) -> tuple[str | None, str | None, str | None]:
    for line in reversed(lines):
        function = FUNCTION.search(line)
        if function:
            module = MODULE.search(line)
            return module.group(1) if module else None, function.group(1), None
        module = MODULE.search(line)
        params = PARAMETER.search(line)
        if module or params:
            return module.group(1) if module else None, None, params.group(0) if params else None
    return None, None, None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", type=Path, default=_default_path())
    parser.add_argument("--context-lines", type=int, default=1000)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.context_lines <= 0:
        parser.error("--context-lines 必须大于 0")
    if not args.log.is_file():
        print(json.dumps({"status": "log_not_found", "path": str(args.log)}, ensure_ascii=False))
        return 2

    lines = args.log.read_text(encoding="gb18030", errors="replace").splitlines()
    matches = [index for index, line in enumerate(lines) if "buildSendMsgReq" in line]
    records = []
    for index in matches:
        start = max(0, index - args.context_lines)
        context = lines[start:index]
        module, function, params = _nearest_evidence(context)
        marker_function = FUNCTION.search(lines[index])
        records.append(
            {
                "line": index + 1,
                "context_start_line": start + 1,
                "module": module,
                "last_function": function,
                "last_parameter_shape": params,
                "emitting_component": (
                    marker_function.group(1).split("::", 1)[0]
                    if marker_function
                    else None
                ),
                "marker": lines[index],
                "preceding_context": context,
            }
        )
    result = {
        "status": "ok",
        "log": str(args.log),
        "line_count": len(lines),
        "build_send_msg_req_count": len(records),
        "latest": (
            {
                key: value
                for key, value in records[-1].items()
                if key not in {"preceding_context", "marker"}
            }
            if records
            else None
        ),
    }
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps({"summary": result, "records": records}, ensure_ascii=False, indent=2), encoding="utf-8")
        result["output"] = str(args.output)
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
