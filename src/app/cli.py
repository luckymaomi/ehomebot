from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.checks import run_check
from app.demo import run_demo
from app.history_commands import run_history_command
from app.launcher import run_bot


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="南航 E 家机器人")
    parser.add_argument("--check", action="store_true", help="检查设置和运行组合")
    parser.add_argument("--settings", type=Path, default=None, help="EhomeBot 设置文件")
    parser.add_argument("--home", type=Path, default=Path(".ehomebot"), help="EhomeBot 本地数据目录")
    parser.add_argument("--export-allowlist", action="store_true", help="导出当前账号的个人和群聊列表")
    parser.add_argument("--account-root", type=Path, default=None, help="E 家账号数据根目录")
    parser.add_argument("--demo", action="store_true", help="使用本地替身运行入口演示")
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["history"]:
        return run_history_command(arguments[1:])
    args = build_parser().parse_args(arguments)
    if args.check:
        return run_check(args.settings, args.home)
    if args.demo:
        return run_demo(args.settings, args.home)
    return run_bot(
        args.settings,
        args.home,
        args.account_root,
        export_only=args.export_allowlist,
    )
