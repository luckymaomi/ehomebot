from __future__ import annotations

import json
import subprocess
import sys
import threading
import uuid
from pathlib import Path

from channels.outbound.correlation import OutboundCorrelation
from core.contracts import DeliveryResult


class EimOutboundSender:
    """Delivers one queued text chunk through the native E 家 protocol."""

    def __init__(
        self,
        *,
        correlation: OutboundCorrelation | None = None,
        repository_root: str | Path | None = None,
        script: str | Path | None = None,
        runner=None,
        timeout: float = 240.0,
    ):
        self.repository_root = Path(repository_root or Path(__file__).resolve().parents[3])
        self.script = Path(
            script
            or self.repository_root
            / "src"
            / "channels"
            / "outbound"
            / "native"
            / "protocol.py"
        )
        self.correlation = correlation or OutboundCorrelation()
        self.runner = runner or subprocess.run
        self.timeout = timeout
        self._lock = threading.Lock()

    def send(self, request):
        if not self.script.is_file():
            return DeliveryResult("failed", request.delivery_id, error="原生发送组件不存在", retryable=False)
        output_root = self.repository_root / "research-output" / "runtime-delivery"
        output_root.mkdir(parents=True, exist_ok=True)
        run_id = uuid.uuid4().hex
        content_path = output_root / f"content-{run_id}.txt"
        evidence_path = output_root / f"delivery-{run_id}.json"
        content_path.write_text(request.text, encoding="utf-8")
        command = [
            sys.executable,
            "-X",
            "utf8",
            str(self.script),
            "--content-file",
            str(content_path),
            "--conversation-type",
            request.conversation.conversation_type,
            "--conversation-id",
            request.conversation.conversation_id,
            "--output",
            str(evidence_path),
        ]
        self.correlation.register(request)
        try:
            with self._lock:
                completed = self.runner(
                    command,
                    cwd=self.repository_root,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.timeout,
                    check=False,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        except subprocess.TimeoutExpired:
            return DeliveryResult("failed", request.delivery_id, error="等待 E 家发送回执超时", retryable=True)
        except OSError as exc:
            return DeliveryResult("failed", request.delivery_id, error=f"无法启动原生发送组件：{exc}", retryable=True)
        finally:
            try:
                content_path.unlink()
            except OSError:
                pass
        payload = self._last_json(completed.stdout)
        if completed.returncode == 0 and payload.get("status") == "ok" and payload.get("ack_result_0_count") == 1:
            return DeliveryResult("sent", request.delivery_id, remote_message_id=str(payload.get("message_id", "")))
        detail = str(payload.get("error") or "").strip()
        if not detail:
            detail = completed.stderr.strip().splitlines()[-1] if completed.stderr.strip() else "未取得 SendMsgAck result:0"
        return DeliveryResult("failed", request.delivery_id, error=detail, retryable=True)

    @staticmethod
    def _last_json(output: str) -> dict[str, object]:
        for line in reversed(output.splitlines()):
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                return value
        return {}
