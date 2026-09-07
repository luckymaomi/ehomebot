"""南航 E 家历史导出独立入口。"""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from history_export.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
