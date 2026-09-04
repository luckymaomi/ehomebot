from __future__ import annotations

import sys


BANNER = r"""
 _____ _   _  ___  __  __ _____ ____   ___ _____  _____
| ____| \ | |/ _ \|  \/  | ____| __ ) / _ \_   _|/ ___|
|  _| |  \| | | | | |\/| |  _| |  _ \| | | || |  \___ \
| |___| |\  | |_| | |  | | |___| |_) | |_| || |   ___) |
|_____|_| \_|\___/|_|  |_|_____|____/ \___/ |_|  |____/
"""


def render_banner(*, ansi: bool | None = None):
    enabled = sys.stdout.isatty() if ansi is None else ansi
    title = "\033[1;36mEhomeBot\033[0m" if enabled else "EhomeBot"
    return f"{BANNER.rstrip()}\n{title} Runtime"
