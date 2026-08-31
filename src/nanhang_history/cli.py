from __future__ import annotations

import argparse
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .capture import AuthCapture
from .cloud import CloudHistory
from .directory import ConversationDirectory
from .errors import HistoryError, LoggedOutError
from .models import HistoryQuery, ProgressEvent
from .output import atomic_json, conversation_output_path
from .xlsx import ImportInstruction, WorkbookFormatError, read_import_instructions, write_conversation_template


def _input_path(value: str) -> Path:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        text = text[1:-1].strip()
    return Path(text)


class CliApp:
    def __init__(self, directory: ConversationDirectory | None = None, cloud: CloudHistory | None = None,
                 capture_factory: Callable[[Path], AuthCapture] = AuthCapture, input_fn=input, output_fn=print,
                 run_root: Path | None = None):
        self.directory = directory or ConversationDirectory()
        self.cloud = cloud or CloudHistory(self.directory)
        self.capture_factory = capture_factory
        self.input = input_fn
        self.output = output_fn
        self.run_root = Path(run_root or Path.cwd() / "research-output" / "runs")
        self.capture_root = self.run_root.parent / "captures"

    def _pause(self, message: str) -> None:
        self.input(message)

    def _health_check(self, label: str) -> dict:
        capture_id = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        capture = self.capture_factory(self.capture_root / capture_id)
        self.output(f"[{label}] 正在检查 E 家登录态并等待有效历史请求。")
        capture.start()
        try:
            result = capture.wait(threading.Event(), self._online)
            if result.get("status") != "captured" or not result.get("authentication"):
                raise HistoryError("auth_not_captured", "未检测到有效历史请求")
            self.output("已检测到有效历史请求。")
            self._pause("请确认客户端操作已完成，按 Enter 继续：")
            return dict(result["authentication"])
        except Exception:
            capture.stop()
            raise
        finally:
            capture.stop()

    @staticmethod
    def _online() -> bool:
        from .runtime import active_eim
        active_eim()
        return True

    def _load_directory(self):
        self._pause("按 Enter 获取全部单聊列表：")
        self.output("正在读取全部单聊列表……")
        username, user_id, refs = self.directory.load()
        personal = [ref for ref in refs if ref.conversation_type == "personal"]
        for index, ref in enumerate(personal, 1):
            self.output(f"单聊 {index}/{len(personal)}：{ref.conversation_title} [{ref.conversation_id}]")
        self.output(f"单聊列表获取完毕，共 {len(personal)} 个。")
        self._pause("按 Enter 获取全部群聊列表：")
        self.output("正在读取全部群聊列表……")
        group_username, group_user_id, group_refs = self.directory.load()
        if group_username != username or group_user_id != user_id:
            raise HistoryError("account_changed", "读取会话目录期间账号发生变化，请重新开始")
        groups = [ref for ref in group_refs if ref.conversation_type == "group"]
        for index, ref in enumerate(groups, 1):
            self.output(f"群聊 {index}/{len(groups)}：{ref.conversation_title} [{ref.conversation_id}]")
        self.output(f"群聊列表获取完毕，共 {len(groups)} 个。")
        return username, user_id, personal + groups

    def _directory_workbook(self, refs) -> Path:
        self._pause("按 Enter 生成会话目录 Excel：")
        default = Path.cwd() / "会话目录.xlsx"
        value = self.input(f"会话目录保存路径（直接 Enter 使用 {default}）：").strip()
        path = _input_path(value) if value else default
        write_conversation_template(path, refs)
        self.output(f"会话目录已生成：{path.resolve()}")
        return path

    def _read_instructions(self) -> list[ImportInstruction]:
        while True:
            value = self.input("请填写开始日期和结束日期后，输入 Excel 路径：").strip()
            try:
                instructions = read_import_instructions(_input_path(value))
            except (WorkbookFormatError, OSError) as exc:
                self.output(f"无法读取导入表：{exc}")
                continue
            self.output(f"已读取 {len(instructions)} 条导出指令。")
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

    def _export(self, authentication: dict, matched) -> int:
        self._pause("按 Enter 开始按 Excel 行导出：")
        default = Path.cwd() / f"历史消息导出-{datetime.now():%Y%m%d-%H%M%S}"
        while True:
            value = self.input(f"导出文件夹（直接 Enter 使用 {default}）：").strip()
            output_root = _input_path(value) if value else default
            try:
                output_root.mkdir(parents=True, exist_ok=False)
            except FileExistsError:
                self.output(f"导出文件夹已存在，请换一个新文件夹：{output_root}")
                continue
            break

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
                "date_ranges": [{"start_date": item.date_range.start_date.isoformat(),
                                 "end_date": item.date_range.end_date.isoformat()} for item in instructions],
                "status": "completed",
                "messages": 0,
                "pages": 0,
                "missing_details": 0,
            }
            self.output(f"开始导出 {position}/{len(tasks)}：{ref.conversation_title} [{ref.conversation_id}]")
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

        all_messages = sum(int(item["messages"]) for item in summaries)
        status = ("completed" if not failures and len(summaries) == len(tasks)
                  and all(item["status"] == "completed" for item in summaries) else "partial")
        summary_path = output_root / "summary.json"
        atomic_json(summary_path, {"status": status, "started_at": started,
                                   "finished_at": datetime.now(timezone.utc).isoformat(),
                                   "selected_sessions": len(tasks), "selected_rows": len(matched),
                                   "processed_sessions": len(summaries), "messages": all_messages,
                                   "sessions": summaries, "failures": failures})
        self.output(f"导出完成：{output_root.resolve()}")
        self.output(f"统计文件：{summary_path.resolve()}，会话 {len(summaries)} 个，消息 {all_messages} 条，状态 {status}")
        return 0 if status == "completed" else 1

    def _progress(self, event: ProgressEvent) -> None:
        current = f"{event.current.conversation_title} " if event.current else ""
        self.output(f"进度：{current}页 {event.pages}，消息 {event.messages}，详情缺失 {event.missing_details}")

    def run(self) -> int:
        try:
            self._health_check("第一次健康检查")
            _username, _user_id, refs = self._load_directory()
            self._directory_workbook(refs)
            instructions = self._read_instructions()
            matched = self._match(instructions, refs)
            self.output(f"已按会话 ID 匹配 {len(matched)} 条指令。")
            authentication = self._health_check("第二次健康检查")
            return self._export(authentication, matched)
        except LoggedOutError as exc:
            self.output(exc.message)
            return 2
        except (HistoryError, WorkbookFormatError, OSError, RuntimeError) as exc:
            self.output(f"操作未完成：{exc}")
            return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="南航 E 家历史消息命令行导出工具")
    parser.add_argument("--check", action="store_true", help="检查 CLI、依赖和关键模块")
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


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.check:
        return check()
    return CliApp().run()
