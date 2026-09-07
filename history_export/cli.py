from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from .workflow import HistoryExportWorkflow
from .xlsx import DateRange, ImportInstruction, WorkbookFormatError, read_import_instructions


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
    parser.add_argument("--non-interactive", action="store_true", help="非交互模式；不提供 --plan 时导出全部会话，正式导出建议提供 --output")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.check:
        print("南航历史独立入口检查通过。")
        return 0
    interactive = not args.non_interactive and sys.stdin.isatty()
    try:
        workflow = HistoryExportWorkflow(account_root=args.account_root, home=args.home)
        identity, conversations, employees, member_names, authentication = workflow.prepare()
        if args.plan is None and args.session_workbook is not None:
            workflow.write_session_template(args.session_workbook, conversations)
            if interactive:
                value = input("如需按 Excel 筛选请输入路径，直接回车执行全量导出：").strip()
                args.plan = Path(value) if value else None
        if args.plan is None:
            instructions = [
                ImportInstruction(ref.conversation_id, ref.conversation_title, ref.conversation_type, DateRange(None, None))
                for ref in conversations
            ]
            print(f"[步骤 2] 未指定 Excel，默认匹配当前账号全部 {len(instructions)} 条会话。")
        else:
            instructions = read_import_instructions(args.plan)
            print(f"[步骤 2] 已读取并匹配 {len(instructions)} 条会话导出指令。")
        matched = workflow.match(instructions, conversations)
        if args.dry_run:
            print("计划校验完成，未开始导出。")
            return 0
        output = args.output or Path.cwd() / f"历史消息导出-{datetime.now():%Y%m%d-%H%M%S}"
        if interactive and not args.yes:
            answer = input(f"确认开始导出到 {output}？[Y/n] ").strip().lower()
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
