"""Read the current eIM main log with its actual GB18030 encoding."""

import argparse
import re
import sys
from pathlib import Path


DEFAULT_LOG_ROOT = Path.home() / "AppData" / "Local" / "Csair" / "eIM" / "log"
DEFAULT_PATTERN = (
    r"queryMsgSession|queryRoamingDetail|ApiGetMsgList|ApiMsgRoamDetail|"
    r"buildSendMsgReq|parseSendMsgAck|addMsgInfo"
)


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def latest_main_log(root):
    files = sorted(root.glob("*.log"), key=lambda path: path.stat().st_mtime, reverse=True)
    if not files:
        raise FileNotFoundError(f"No main log found below {root}")
    return files[0]


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, help="Explicit eIM main log path")
    parser.add_argument("--pattern", default=DEFAULT_PATTERN, help="Case-insensitive regular expression")
    parser.add_argument("--context", type=int, default=0, help="Lines of context around every match")
    parser.add_argument("--last", type=int, default=0, help="Only inspect the last N lines; zero means all")
    return parser.parse_args()


def main():
    args = parse_args()
    path = args.log or latest_main_log(DEFAULT_LOG_ROOT)
    lines = path.read_text(encoding="gb18030").splitlines()
    offset = 0
    if args.last > 0 and len(lines) > args.last:
        offset = len(lines) - args.last
        lines = lines[-args.last :]

    pattern = re.compile(args.pattern, re.IGNORECASE)
    selected = set()
    for index, line in enumerate(lines):
        if pattern.search(line):
            start = max(0, index - args.context)
            stop = min(len(lines), index + args.context + 1)
            selected.update(range(start, stop))

    for index in sorted(selected):
        print(f"{offset + index + 1}:{lines[index]}")


if __name__ == "__main__":
    main()
