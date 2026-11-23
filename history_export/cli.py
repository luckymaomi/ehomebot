from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from .paths import default_session_workbook_path, parse_user_path
from .workflow import HistoryExportWorkflow
from .xlsx import WorkbookFormatError, read_import_instructions


def _read_plan_path(prompt: str, *, default: Path | None = None) -> Path:
    while True:
        raw = input(prompt).strip()
        if not raw:
            if default is None:
                print("请输入会话目录 Excel 文件路径。")
                continue
            return default
        try:
            return parse_user_path(raw)
        except ValueError as exc:
            print(f"路径无效：{exc}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="南航 E 家历史查询与导出（独立入口）")
    parser.add_argument("--check", action="store_true", help="检查独立历史入口")
    parser.add_argument("--account-root", type=Path, default=None, help="E 家账号数据根目录")
    parser.add_argument("--home", type=Path, default=Path(".ehomebot"), help="EhomeBot 本地数据目录")
    parser.add_argument("--session-workbook", type=Path, default=None, help="会话目录 Excel 输出路径")
    parser.add_argument("--plan", type=Path, default=None, help="已填写日期的会话目录 Excel")
    parser.add_argument("--output", type=Path, default=None, help="历史导出目录")
    parser.add_argument("--dry-run", action="store_true", help="只校验计划，不导出历史")
    parser.add_argument("--yes", action="store_true", help="跳过导出确认")
    parser.add_argument("--non-interactive", action="store_true", help="非交互模式，必须提供 --plan；正式导出还需 --output")
    return parser


def _show_conversations(conversations) -> None:
    personal = [item for item in conversations if item.conversation_type == "personal"]
    groups = [item for item in conversations if item.conversation_type == "group"]
    print(f"[步骤 0] 当前账号可导出会话：个人 {len(personal)} 个，群聊 {len(groups)} 个。")
    for label, items in (("个人", personal), ("群聊", groups)):
        for index, item in enumerate(items, 1):
            print(f"{label} {index}/{len(items)}：{item.conversation_title} [{item.conversation_id}]")


def _show_matched(matched) -> None:
    print(f"[步骤 2] 已读取并匹配 {len(matched)} 条会话导出指令：")
    for index, (ref, instruction) in enumerate(matched, 1):
        start = instruction.date_range.start_date.isoformat() if instruction.date_range.start_date else "起始不限"
        end = instruction.date_range.end_date.isoformat() if instruction.date_range.end_date else "结束不限"
        print(f"{index}. {ref.conversation_title} [{ref.conversation_type}] {start} 至 {end}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.check:
        print("南航历史独立入口检查通过。")
        return 0
    interactive = not args.non_interactive and sys.stdin.isatty()
    if args.non_interactive and args.plan is None:
        print("--non-interactive 必须提供 --plan", file=sys.stderr)
        return 2
    try:
        workflow = HistoryExportWorkflow(account_root=args.account_root, home=args.home)
        identity, conversations, employees, member_names, authentication = workflow.prepare()
        if args.plan is None:
            if interactive:
                _show_conversations(conversations)
                answer = input("确认以上导出名单并生成会话目录 Excel？按 Enter 继续，输入 N 取消：").strip().lower()
                if answer in {"n", "no", "否", "q", "quit"}:
                    print("已取消历史导出。")
                    return 130
            workbook_path = args.session_workbook or default_session_workbook_path()
            workflow.write_session_template(workbook_path, conversations)
            if not interactive:
                print(
                    f"请填写开始日期、结束日期后重新运行：python -X utf8 nanhang_history.py "
                    f'--plan "{workbook_path}" --output 历史消息导出'
                )
                return 0
            args.plan = _read_plan_path(
                "填写开始日期、结束日期后请输入 Excel 路径（直接回车使用上面文件）：",
                default=workbook_path,
            )
        while True:
            try:
                instructions = read_import_instructions(args.plan)
                break
            except (WorkbookFormatError, OSError) as exc:
                if not interactive:
                    raise
                print(f"无法读取导入表：{exc}")
                args.plan = _read_plan_path(
                    "请修正 Excel 后重新输入路径（直接 Enter 重读当前文件）：",
                    default=args.plan,
                )
        matched = workflow.match(instructions, conversations)
        _show_matched(matched)
        if args.dry_run:
            print("计划校验完成，未开始导出。")
            return 0
        output = args.output or Path.cwd() / f"历史消息导出-{datetime.now():%Y%m%d-%H%M%S}"
        if interactive and not args.yes:
            answer = input(f"确认以上名单导出到 {output}？按 Enter 开始，输入 N 取消：").strip().lower()
            if answer in {"n", "no", "否"}:
                print("已取消历史导出。")
                return 130
        workflow.export(
            identity=identity,
            conversations=conversations,
            employees=employees,
            member_names=member_names,
            authentication=authentication,
            matched=matched,
            output_root=output,
        )
        return 0
    except (KeyboardInterrupt, EOFError):
        print("已取消历史导出。", file=sys.stderr)
        return 130
    except (WorkbookFormatError, OSError, RuntimeError, ValueError) as exc:
        print(f"历史导出未完成：{exc}", file=sys.stderr)
        return 1
