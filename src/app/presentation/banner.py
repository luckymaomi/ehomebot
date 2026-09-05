from __future__ import annotations

import sys

try:
    from pyfiglet import Figlet
except ImportError:  # pragma: no cover
    Figlet = None


_FALLBACK_BANNER = r"""
 ______ _   _                 ____        _
|  ____| | | |               |  _ \      | |
| |__  | |_| |__   ___  _ __ | |_) | ___ | |_
|  __| | __| '_ \ / _ \| '_ \|  _ < / _ \| __|
| |____| |_| | | | (_) | | | | |_) | (_) | |_
|______|\__|_| |_|\___/|_| |_|____/ \___/ \__|
"""


def render_banner(*, ansi: bool | None = None) -> str:
    enabled = sys.stdout.isatty() if ansi is None else ansi
    wordmark = _wordmark()
    if enabled:
        wordmark = f"\033[1;36m{wordmark}\033[0m"
        title = "\033[1;36mEhomeBot\033[0m"
    else:
        title = "EhomeBot"
    return f"{wordmark}\n{title}"


def _wordmark() -> str:
    if Figlet is None:
        return _FALLBACK_BANNER.strip("\n")
    try:
        return Figlet(font="ansi_shadow", width=120).renderText("EhomeBot").rstrip()
    except Exception:
        return _FALLBACK_BANNER.strip("\n")
