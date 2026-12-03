#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""临时试听：用 edge-tts 播报「谁说了什么」。

用法:
  python -X utf8 scripts/try_edge_tts.py
  python -X utf8 scripts/try_edge_tts.py --sender 张三 --text 下午三点开会
  python -X utf8 scripts/try_edge_tts.py --list-voices
"""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path


DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
DEFAULT_SENDER = "张三"
DEFAULT_TEXT = "下午三点开会，别忘了带材料"


def build_utterance(sender: str, text: str) -> str:
    sender = sender.strip() or "某人"
    text = text.strip() or "（空消息）"
    return f"有一条新的个人消息：{sender}说：{text}"


async def list_zh_voices() -> None:
    import edge_tts

    voices = await edge_tts.list_voices()
    zh = [v for v in voices if str(v.get("Locale", "")).startswith("zh-")]
    zh.sort(key=lambda item: (item.get("Locale", ""), item.get("ShortName", "")))
    for voice in zh:
        print(
            f"{voice.get('ShortName')} | {voice.get('Locale')} | "
            f"{voice.get('Gender')} | {voice.get('FriendlyName')}"
        )


async def synthesize(utterance: str, voice: str, output: Path) -> None:
    import edge_tts

    communicate = edge_tts.Communicate(utterance, voice)
    await communicate.save(str(output))


def play_mp3(path: Path) -> None:
    # 用 PowerShell MediaPlayer 同步播放，避免额外 Python 播放依赖。
    ps = f"""
Add-Type -AssemblyName presentationCore
$player = New-Object System.Windows.Media.MediaPlayer
$player.Open([Uri]::new((Resolve-Path -LiteralPath '{path.as_posix()}')))
$player.Play()
while ($player.NaturalDuration.HasTimeSpan -eq $false) {{ Start-Sleep -Milliseconds 50 }}
$ms = [int]($player.NaturalDuration.TimeSpan.TotalMilliseconds + 200)
Start-Sleep -Milliseconds $ms
$player.Stop()
$player.Close()
"""
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        raise RuntimeError(
            "播放失败:\n"
            f"stdout={completed.stdout.strip()}\n"
            f"stderr={completed.stderr.strip()}"
        )


async def run(sender: str, text: str, voice: str, keep: Path | None) -> Path:
    utterance = build_utterance(sender, text)
    if keep is None:
        output = Path(tempfile.gettempdir()) / "ehomebot_try_edge_tts.mp3"
    else:
        keep.parent.mkdir(parents=True, exist_ok=True)
        output = keep

    print(f"播报文本: {utterance}")
    print(f"音色: {voice}")
    print(f"输出: {output}")
    await synthesize(utterance, voice, output)
    print("合成完成，开始播放…")
    play_mp3(output)
    print("播放结束")
    return output


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="临时试听 edge-tts 消息播报")
    parser.add_argument("--sender", default=DEFAULT_SENDER, help="发送人显示名")
    parser.add_argument("--text", default=DEFAULT_TEXT, help="消息正文")
    parser.add_argument("--voice", default=DEFAULT_VOICE, help="edge-tts 音色")
    parser.add_argument(
        "--keep",
        type=Path,
        default=Path("research-output/try_edge_tts.mp3"),
        help="保留合成 mp3 的路径",
    )
    parser.add_argument("--list-voices", action="store_true", help="列出中文音色后退出")
    parser.add_argument("--no-play", action="store_true", help="只合成不播放")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv if argv is not None else sys.argv[1:])
    if args.list_voices:
        asyncio.run(list_zh_voices())
        return 0

    utterance = build_utterance(args.sender, args.text)

    async def _main() -> None:
        output = args.keep
        output.parent.mkdir(parents=True, exist_ok=True)
        print(f"播报文本: {utterance}")
        print(f"音色: {args.voice}")
        print(f"输出: {output}")
        await synthesize(utterance, args.voice, output)
        print("合成完成")
        if args.no_play:
            return
        print("开始播放…")
        play_mp3(output)
        print("播放结束")

    asyncio.run(_main())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
