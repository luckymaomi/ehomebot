from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from universal_query.roster import CrewRosterError, DEFAULT_ROSTER_SOURCE, sync_crew_roster


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从机组花名册生成 EhomeBot 私有姓名映射")
    parser.add_argument("--source", type=Path, default=DEFAULT_ROSTER_SOURCE, help="机组花名册 Excel 路径")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / ".ehomebot" / "crew_roster.json",
        help="私有映射输出路径",
    )
    args = parser.parse_args(argv)
    try:
        result = sync_crew_roster(args.source, args.output)
    except CrewRosterError as exc:
        print(f"机组花名册同步失败：{exc}")
        return 1
    print(f"机组花名册同步完成：共 {result.entry_count} 条映射，已写入 {result.output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
