from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
from pathlib import Path

from .errors import HistoryError

OUTPUT_PREFIX = "EHOMEBOT_CAPTURE "


def _mitmdump() -> str:
    found = shutil.which("mitmdump.exe") or shutil.which("mitmdump")
    if found:
        return found
    fallback = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "mitmproxy" / "bin" / "mitmdump.exe"
    if fallback.is_file():
        return str(fallback)
    raise HistoryError("capture_unavailable", "找不到 mitmdump.exe，请安装 mitmproxy 桌面程序")


class AuthCapture:
    def __init__(self, run_dir: Path):
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.status_path = self.run_dir / "capture.status.json"
        self.capture_path = self.run_dir / "capture.mitm"
        self.process: subprocess.Popen | None = None
        self.reader: threading.Thread | None = None
        self.events: queue.Queue[str] = queue.Queue()
        self.diagnostics: list[str] = []

    def start(self) -> None:
        addon = Path(__file__).with_name("capture_addon.py")
        env = os.environ.copy()
        env["EHOMEBOT_CAPTURE_STATUS"] = str(self.status_path)
        command = [_mitmdump(), "-q", "--mode", "local:eIM.exe", "--save-stream-file", str(self.capture_path),
                   "--set", "save_stream_filter=~u /remote-message-client/message/", "-s", str(addon)]
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                            bufsize=1, env=env,
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as exc:
            raise HistoryError("capture_unavailable", "无法启动 mitmdump 现场捕获") from exc
        self.reader = threading.Thread(target=self._read_output, name="ehomebot-auth-capture", daemon=True)
        self.reader.start()

    def _read_output(self) -> None:
        process = self.process
        if process is None or process.stdout is None:
            return
        for raw_line in process.stdout:
            line = raw_line.rstrip("\r\n")
            if line.startswith(OUTPUT_PREFIX):
                self.events.put(line.removeprefix(OUTPUT_PREFIX))
            elif line:
                self.diagnostics.append(line)
                del self.diagnostics[:-10]

    def wait(self, stop) -> dict:
        while True:
            if stop.is_set():
                return {"status": "stopped"}
            try:
                raw_event = self.events.get(timeout=0.5)
            except queue.Empty:
                if self.process is not None and self.process.poll() is not None:
                    detail = self.diagnostics[-1] if self.diagnostics else "mitmdump 已提前退出"
                    raise HistoryError("capture_unavailable", f"现场捕获异常结束：{detail}")
                continue
            try:
                event = json.loads(raw_event)
            except ValueError:
                continue
            if event.get("status") == "logged_out":
                continue
            authentication = event.get("authentication")
            if event.get("status") == "captured" and isinstance(authentication, dict):
                return {"status": "captured", "authentication": authentication}

    def stop(self) -> None:
        process = self.process
        if process is None:
            return
        if process.poll() is None and process.stdin is not None:
            try:
                process.stdin.write("\n")
                process.stdin.flush()
                process.wait(timeout=5)
            except (BrokenPipeError, OSError, subprocess.TimeoutExpired):
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)
        self.process = None
        reader = self.reader
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=3)
        self.reader = None
