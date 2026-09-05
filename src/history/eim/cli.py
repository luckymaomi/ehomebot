from __future__ import annotations

import argparse
import json
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .capture import AuthCapture
from .cloud import CloudHistory
from .directory import ConversationDirectory
from .errors import HistoryError, LoggedOutError
from .history_tools import derive, search_events, sessions, statistics
from .models import HistoryQuery, ProgressEvent
from .output import atomic_json, conversation_output_path
from .plans import read_plan
from .ui import EventSink, TerminalUI
from .xlsx import ImportInstruction, WorkbookFormatError, read_import_instructions, write_conversation_template


def _input_path(value: str) -> Path:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        text = text[1:-1].strip()
    return Path(text)


class CliApp:
    def __init__(self, directory: ConversationDirectory | None = None, cloud: CloudHistory | None = None,
                 capture_factory: Callable[[Path], AuthCapture] = AuthCapture, input_fn=input, output_fn=print,
                 run_root: Path | None = None, *, events_mode: str = "text", event_output_fn=None,
                 wait_auth: float | None = None, interactive: bool = True, confirm: bool = True,
                 online_check: Callable[[], bool] | None = None):
        self.directory = directory or ConversationDirectory()
        self.cloud = cloud or CloudHistory(self.directory)
        self.capture_factory = capture_factory
        self.input = input_fn
        self.output = output_fn if output_fn is not print else TerminalUI(output_fn)
        self.events = EventSink(events_mode, event_output_fn or sys.stdout)
        self.wait_auth = wait_auth
        self.interactive = interactive
        self.confirm = confirm
        self.online_check = online_check or (self._online if capture_factory is AuthCapture else (lambda: True))
        self.run_root = Path(run_root or Path.cwd() / "research-output" / "runs")
        self.capture_root = self.run_root.parent / "captures"

    def _pause(self, message: str) -> None:
        if self.interactive and self.confirm:
            self.input(message)

    def _health_check(self, label: str) -> dict:
        capture_id = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        capture = self.capture_factory(self.capture_root / capture_id)
        self.output(f"[{label}] 正在等待 E 家登录并捕获有效历史请求。")
        self.events.emit("stage", "auth", "waiting", label=label)
        capture.start()
        stop = threading.Event()
        timer = None
        if self.wait_auth and self.wait_auth > 0:
            timer = threading.Timer(self.wait_auth, stop.set)
            timer.daemon = True
            timer.start()
        online_seen = False

        def online_waiting() -> bool:
            nonlocal online_seen
            try:
                result = self._online()
                online_seen = True
                return result
            except LoggedOutError:
                if online_seen:
                    raise
                # Before the first successful probe, allow the user to start or log into E 家.
                return True

        try:
            # The first capture intentionally waits while the user starts or logs into E 家.
            result = capture.wait(stop, online_waiting)
            if result.get("status") == "stopped":
                raise HistoryError("auth_timeout", "等待 E 家登录超时")
            if result.get("status") != "captured" or not result.get("authentication"):
                raise HistoryError("auth_not_captured", "未检测到有效历史请求")
            self.output("已检测到有效历史请求。")
            authentication = dict(result["authentication"])
            self.events.emit("stage", "auth", "captured", authenticated=True)
            return authentication
        except Exception:
            self.events.emit("stage", "auth", "failed")
            capture.stop()
            raise
        finally:
            if timer is not None:
                timer.cancel()
            capture.stop()

    @staticmethod
    def _online() -> bool:
        from channels.eim.client import active_client
        from channels.eim.errors import EimUnavailableError
        try:
            active_client()
        except EimUnavailableError as exc:
            raise LoggedOutError() from exc
        return True

    def _load_directory(self):
        self.output("正在读取全部单聊列表……")
        username, user_id, refs = self.directory.load()
        personal = [ref for ref in refs if ref.conversation_type == "personal"]
        for index, ref in enumerate(personal, 1):
            self.output(f"单聊 {index}/{len(personal)}：{ref.conversation_title} [{ref.conversation_id}]")
        self.output(f"单聊列表获取完毕，共 {len(personal)} 个。")
        self.output("正在读取全部群聊列表……")
        group_username, group_user_id, group_refs = self.directory.load()
        if group_username != username or group_user_id != user_id:
            raise HistoryError("account_changed", "读取会话目录期间账号发生变化，请重新开始")
        groups = [ref for ref in group_refs if ref.conversation_type == "group"]
        for index, ref in enumerate(groups, 1):
            self.output(f"群聊 {index}/{len(groups)}：{ref.conversation_title} [{ref.conversation_id}]")
        self.output(f"群聊列表获取完毕，共 {len(groups)} 个。")
        refs = personal + groups
        self.events.emit("stage", "directory", "completed", personal=len(personal), groups=len(groups), sessions=len(refs))
        return username, user_id, refs

    def _directory_workbook(self, refs) -> Path:
        default = Path.cwd() / "会话目录.xlsx"
        value = self.input(f"会话目录保存路径（直接 Enter 使用 {default}）：").strip()
        path = _input_path(value) if value else default
        write_conversation_template(path, refs)
        self.output(f"会话目录已生成：{path.resolve()}")
        return path

    def _read_instructions(self, plan_path: Path | None = None) -> list[ImportInstruction]:
        if plan_path is not None:
            try:
                instructions = read_plan(plan_path)
            except (WorkbookFormatError, OSError) as exc:
                raise WorkbookFormatError(str(exc)) from exc
            self.output(f"已读取 {len(instructions)} 条导出指令。")
            self.events.emit("stage", "plan", "completed", path=str(plan_path), rows=len(instructions))
            return instructions
        while True:
            value = self.input("请填写开始日期和结束日期后，输入 Excel 路径：").strip()
            try:
                instructions = read_import_instructions(_input_path(value))
            except (WorkbookFormatError, OSError) as exc:
                self.output(f"无法读取导入表：{exc}")
                continue
            self.output(f"已读取 {len(instructions)} 条导出指令。")
            self.events.emit("stage", "plan", "completed", path=str(_input_path(value)), rows=len(instructions))
            return instructions

    def _match(self, instructions, refs):
        by_key = {(ref.conversation_type, str(ref.conversation_id)): ref for ref in refs}
        matched = []
        for item in instructions:
            ref = by_key.get((item.conversation_type, str(item.conversation_id)))
            if ref is None:
                raise WorkbookFormatError(f"会话 ID 不存在：{item.conversation_id}")
            if item.conversation_name and item.conversation_name != ref.conversation_title:
                self.output(f"名称仅供核对：{item.conversation_id} 当前为“{ref.conversation_title}”，表中为“{item.conversation_name}”")
            matched.append((ref, item))
        return matched

    def _export(self, authentication: dict, matched, output_root: Path | None = None) -> int:
        default = Path.cwd() / f"历史消息导出-{datetime.now():%Y%m%d-%H%M%S}"
        if output_root is None:
            while True:
                value = self.input(f"导出文件夹（直接 Enter 使用 {default}）：").strip()
                output_root = _input_path(value) if value else default
                try:
                    output_root.mkdir(parents=True, exist_ok=False)
                except FileExistsError:
                    self.output(f"导出文件夹已存在，请换一个新文件夹：{output_root}")
                    continue
                break
        else:
            output_root = Path(output_root)
            try:
                output_root.mkdir(parents=True, exist_ok=False)
            except FileExistsError:
                raise HistoryError("output_exists", f"导出文件夹已存在：{output_root}")

        tasks = {}
        for ref, instruction in matched:
            task = tasks.setdefault(ref.key, {"ref": ref, "instructions": []})
            task["instructions"].append(instruction)

        summaries: list[dict] = []
        started = datetime.now(timezone.utc).isoformat()
        failures: list[dict] = []
        for position, task in enumerate(tasks.values(), 1):
            ref = task["ref"]
            instructions = task["instructions"]
            output_path = conversation_output_path(output_root, ref)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            seen_ids: set[str] = set()
            session_summary = {
                "conversation_id": ref.conversation_id,
                "conversation_type": ref.conversation_type,
                "conversation_title": ref.conversation_title,
                "file": output_path.relative_to(output_root).as_posix(),
                "date_ranges": [{"start_date": item.date_range.start_date.isoformat() if item.date_range.start_date else None,
                                 "end_date": item.date_range.end_date.isoformat() if item.date_range.end_date else None} for item in instructions],
                "status": "completed",
                "messages": 0,
                "pages": 0,
                "missing_details": 0,
            }
            self.output(f"开始导出 {position}/{len(tasks)}：{ref.conversation_title} [{ref.conversation_id}]")
            self.events.emit("session", "export", "running", conversation_id=ref.conversation_id,
                             conversation_type=ref.conversation_type, position=position, total_sessions=len(tasks))
            with output_path.open("x", encoding="utf-8", newline="\n") as stream:
                for item in instructions:
                    query = HistoryQuery("cloud", item.date_range, (ref,))
                    try:
                        result = self.cloud.export(query, stream, self._progress, threading.Event(), authentication, seen_ids)
                        session_summary["messages"] += int(result.get("messages", 0))
                        session_summary["pages"] += int(result.get("pages", 0))
                        session_summary["missing_details"] += int(result.get("missing_details", 0))
                        if result.get("status") != "completed":
                            session_summary["status"] = "partial"
                    except LoggedOutError:
                        raise
                    except HistoryError as exc:
                        session_summary["status"] = "partial"
                        failures.append({"conversation_id": ref.conversation_id, "code": exc.code,
                                         "message": exc.message, "file": session_summary["file"]})
                        self.output(f"会话导出失败：{exc.message}")
            summaries.append(session_summary)
            self.events.emit("session", "export", session_summary["status"], conversation_id=ref.conversation_id,
                             conversation_type=ref.conversation_type, messages=session_summary["messages"],
                             pages=session_summary["pages"], missing_details=session_summary["missing_details"])

        all_messages = sum(int(item["messages"]) for item in summaries)
        status = ("completed" if not failures and len(summaries) == len(tasks)
                  and all(item["status"] == "completed" for item in summaries) else "partial")
        summary_path = output_root / "summary.json"
        atomic_json(summary_path, {"schema_version": "1.0", "status": status, "started_at": started,
                                   "finished_at": datetime.now(timezone.utc).isoformat(),
                                   "selected_sessions": len(tasks), "selected_rows": len(matched),
                                   "processed_sessions": len(summaries), "messages": all_messages,
                                   "sessions": summaries, "failures": failures})
        self.output(f"导出完成：{output_root.resolve()}")
        self.output(f"统计文件：{summary_path.resolve()}，会话 {len(summaries)} 个，消息 {all_messages} 条，状态 {status}")
        self.events.emit("finished", "export", status, summary_file=str(summary_path), messages=all_messages,
                         sessions=len(summaries))
        return 0 if status == "completed" else 1

    def _progress(self, event: ProgressEvent) -> None:
        current = f"{event.current.conversation_title} " if event.current else ""
        self.output(f"进度：{current}页 {event.pages}，消息 {event.messages}，详情缺失 {event.missing_details}")
        if event.current:
            self.events.emit("progress", "export", "running", conversation_id=event.current.conversation_id,
                             pages=event.pages, messages=event.messages, missing_details=event.missing_details)

    def run(self, plan_path: Path | None = None, output_root: Path | None = None, *, dry_run: bool = False,
            auth_mode: str = "reuse") -> int:
        try:
            authentication = self._health_check("健康检查")
            _username, _user_id, refs = self._load_directory()
            if plan_path is None:
                self._directory_workbook(refs)
            instructions = self._read_instructions(plan_path)
            matched = self._match(instructions, refs)
            self.output(f"已按会话 ID 匹配 {len(matched)} 条指令。")
            self.events.emit("stage", "match", "completed", rows=len(matched))
            if dry_run:
                self.output("计划校验完成，未开始导出。")
                self.events.emit("finished", "dry_run", "completed", rows=len(matched))
                return 0
            self._pause("确认开始导出，按 Enter 继续：")
            if auth_mode == "refresh":
                authentication = self._health_check("重新捕获认证")
            self.online_check()
            return self._export(authentication, matched, output_root)
        except (KeyboardInterrupt, EOFError):
            self.events.emit("finished", "run", "cancelled")
            self.output("已取消操作。")
            return 130
        except LoggedOutError as exc:
            self.events.emit("error", "run", "logged_out", error=exc.as_dict()["error"])
            self.events.emit("finished", "run", "logged_out", code=exc.code)
            self.output(exc.message)
            return 2
        except (HistoryError, WorkbookFormatError, OSError, RuntimeError) as exc:
            error = exc.as_dict()["error"] if isinstance(exc, HistoryError) else {
                "code": "operation_failed", "message": str(exc), "retryable": False, "stage": "run"
            }
            self.events.emit("error", "run", "failed", error=error)
            self.events.emit("finished", "run", "failed", code=error["code"])
            self.output(f"操作未完成：{exc}")
            return 1


class CliArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise HistoryError("usage_error", message, stage="cli", details={"usage": self.format_usage().strip()})


def build_parser() -> argparse.ArgumentParser:
    parser = CliArgumentParser(description="南航 E 家历史消息命令行导出工具")
    parser.add_argument("--check", action="store_true", help="检查 CLI、依赖和关键模块")
    parser.add_argument("command", nargs="?", choices=["export", "validate", "sessions", "messages", "stats", "derive"], help="历史操作（省略进入交互向导）")
    parser.add_argument("action", nargs="?", choices=["list", "search"], help="sessions/messages 子命令")
    parser.add_argument("--plan", type=Path, help="JSON 或 XLSX 导出计划；JSON 可使用 - 从 stdin 读取")
    parser.add_argument("--output", type=Path, help="导出文件夹")
    parser.add_argument("--auth", choices=["reuse", "refresh"], default="reuse", help="认证捕获策略")
    parser.add_argument("--events", choices=["text", "ndjson"], default="text", help="机器事件输出格式")
    parser.add_argument("--wait-auth", type=float, default=None, help="等待首次认证的秒数")
    parser.add_argument("--dry-run", action="store_true", help="只校验计划和会话匹配")
    parser.add_argument("--yes", action="store_true", help="跳过最终确认")
    parser.add_argument("--non-interactive", action="store_true", help="不读取交互输入；需提供 --plan，正式导出再提供 --output")
    parser.add_argument("--input", type=Path, help="已有导出根目录（查询/统计/派生）")
    parser.add_argument("--format", choices=["json", "ndjson"], default="json", help="查询结果格式")
    parser.add_argument("--text", help="消息搜索文本包含匹配")
    parser.add_argument("--regex", help="消息搜索正则匹配")
    parser.add_argument("--conversation-id", default="", help="按会话 ID 搜索")
    parser.add_argument("--sender-id", default="", help="按发送人 ID 搜索")
    parser.add_argument("--message-type", default="", help="按消息类型搜索")
    parser.add_argument("--message-kind", default="", help="按稳定消息类别搜索，如 text、image、file")
    parser.add_argument("--start", help="搜索开始时间（ISO-8601）")
    parser.add_argument("--end", help="搜索结束时间（ISO-8601）")
    parser.add_argument("--offset", type=int, default=0, help="分页偏移量，默认 0")
    parser.add_argument("--limit", type=int, default=100, help="最多返回的会话或搜索结果数，默认 100")
    parser.add_argument("--rules", type=Path, help="derive 使用的 JSON 规则文件")
    parser.add_argument("--chunk-size", type=int, default=20, help="derive 每个 AI chunk 的消息数")
    return parser


def check() -> int:
    try:
        import openpyxl  # noqa: F401
        from . import capture, cloud, directory, protocol, snapshot, xlsx  # noqa: F401
        capture._mitmdump()
    except Exception as exc:
        print(f"CLI check failed: {exc}")
        return 1
    required = [Path(__file__).with_name("capture_addon.py")]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        print("CLI check failed: " + ", ".join(missing))
        return 1
    print("CLI check passed.")
    return 0


def _print_result(value, output_format: str, *, stream=sys.stdout) -> None:
    if output_format == "ndjson" and isinstance(value, list):
        for item in value:
            print(json.dumps(item, ensure_ascii=False, separators=(",", ":")), file=stream)
        return
    print(json.dumps(value, ensure_ascii=False, separators=(",", ":")), file=stream)


def _page(items: list[dict], offset: int, limit: int) -> tuple[list[dict], bool]:
    if offset < 0:
        raise ValueError("offset 必须大于或等于 0")
    if limit < 1:
        raise ValueError("limit 必须大于 0")
    page = items[offset:offset + limit + 1]
    return page[:limit], len(page) > limit


def _run_history_command(args) -> int:
    from .plans import read_plan
    try:
        if args.command == "validate":
            if args.plan is None:
                raise HistoryError("plan_required", "validate 需要 --plan", stage="validate")
            rows = read_plan(args.plan)
            result = {"schema_version": "1.0", "status": "valid", "rows": len(rows)}
        elif args.command == "sessions":
            if args.action != "list" or args.input is None:
                raise HistoryError("usage_error", "sessions list 需要 --input", stage="sessions")
            values, has_more = _page(sessions(args.input), args.offset, args.limit)
            result = values if args.format == "ndjson" else {
                "schema_version": "1.0", "items": values,
                "page": {"offset": args.offset, "limit": args.limit,
                         "returned": len(values), "has_more": has_more}}
        elif args.command == "messages":
            if args.action != "search" or args.input is None:
                raise HistoryError("usage_error", "messages search 需要 --input", stage="messages")
            events = search_events(args.input, text=args.text or "",
                regex=args.regex or "", conversation_id=args.conversation_id or "",
                sender_id=args.sender_id or "", message_type=args.message_type or "",
                message_kind_filter=args.message_kind or "",
                start=args.start, end=args.end, offset=args.offset, limit=args.limit + 1)
            has_more = len(events) > args.limit
            values = [event.as_dict() for event in events[:args.limit]]
            result = values if args.format == "ndjson" else {
                "schema_version": "1.0", "items": values,
                "page": {"offset": args.offset, "limit": args.limit,
                         "returned": len(values), "has_more": has_more}}
        elif args.command == "stats":
            if args.input is None:
                raise HistoryError("input_required", "stats 需要 --input", stage="stats")
            result = statistics(args.input)
        elif args.command == "derive":
            if args.input is None or args.output is None:
                raise HistoryError("input_output_required", "derive 需要 --input 和 --output", stage="derive")
            result = derive(args.input, args.output, args.rules, args.chunk_size)
        else:
            raise HistoryError("usage_error", "未知历史命令", stage="cli")
        _print_result(result, args.format)
        return 0
    except HistoryError as exc:
        _print_result(exc.as_dict(), args.format, stream=sys.stderr)
        return 2 if exc.code in {"logged_out", "usage_error", "plan_required", "input_required", "input_output_required"} else 1
    except ValueError as exc:
        error = HistoryError("invalid_argument", str(exc), stage=getattr(args, "command", "cli"))
        _print_result(error.as_dict(), args.format, stream=sys.stderr)
        return 2
    except (OSError, RuntimeError) as exc:
        error = HistoryError("operation_failed", str(exc), stage=getattr(args, "command", "cli"))
        _print_result(error.as_dict(), args.format, stream=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
    except HistoryError as exc:
        print(json.dumps(exc.as_dict(), ensure_ascii=False, separators=(",", ":")), file=sys.stderr)
        return 2
    if args.check:
        return check()
    if args.command and args.command != "export":
        return _run_history_command(args)
    if args.non_interactive and (args.plan is None or (args.output is None and not args.dry_run)):
        print("--non-interactive 必须提供 --plan，正式导出还必须提供 --output", file=sys.stderr)
        return 2
    interactive = not args.non_interactive
    output_fn = print if args.events == "text" else (lambda message: print(message, file=sys.stderr))
    app = CliApp(output_fn=output_fn, events_mode=args.events, wait_auth=args.wait_auth,
                 interactive=interactive, confirm=not args.yes)
    return app.run(plan_path=args.plan, output_root=args.output, dry_run=args.dry_run, auth_mode=args.auth)
