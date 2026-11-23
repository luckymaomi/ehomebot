"""人工发送图片时的综合只读采集：SENDMSG、附件头、Qt/WinHTTP、本地打开与 ACK。

不自动发送、不改写参数、不恢复 2026-09-10 已删除的上传深钩脚本。默认附加
唯一 eIM.exe，并可选附加全部 CefViewWing.exe，以便观察 CEF 侧 HTTP。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import frida

ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "history" / "eim").is_dir())
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from history.eim.snapshot import discover_account_root  # noqa: E402

SCRIPT = Path(__file__).with_name("capture_image_send.js")
BUILD_PATTERN = re.compile(r"buildSendMsgReq.*?msgID:\s*(\d+)")
ACK_PATTERN = re.compile(r"SendMsgAck.*?msgID:\s*(\d+)\s*,\s*result:\s*(-?\d+)")
URL_PATTERN = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
TOKENISH_PATTERN = re.compile(
    r"(requestToken|fileToken|file_token|upload|downloadV2|msgImg|token)",
    re.IGNORECASE,
)


def _login_state() -> dict[str, object]:
    command = (
        "Get-CimInstance Win32_Process | Where-Object {$_.Name -eq 'eIM.exe'} | "
        "Select-Object -First 1 ProcessId,CommandLine | ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return {"process_query_ok": result.returncode == 0, "eim_running": bool(result.stdout.strip())}


def _current_log_path() -> Path:
    account_root = discover_account_root()
    return account_root.parent / "log" / f"{datetime.now():%Y%m%d}.log"


def _read_log_delta(path: Path, offset: int) -> tuple[str, int]:
    size = path.stat().st_size
    if size < offset:
        raise RuntimeError(f"eIM 日志在采集期间被截断：{path}")
    with path.open("rb") as stream:
        stream.seek(offset)
        text = stream.read().decode("gb18030", errors="replace")
    return text, size


def _target_processes(device: frida.core.Device, attach_cef: bool) -> list[tuple[str, int]]:
    selected: list[tuple[str, int]] = []
    eim = [item for item in device.enumerate_processes() if item.name.lower() == "eim.exe"]
    if len(eim) != 1:
        raise RuntimeError(f"需要恰好一个运行中的 eIM.exe，当前为 {len(eim)} 个")
    selected.append((eim[0].name, int(eim[0].pid)))
    if attach_cef:
        for item in device.enumerate_processes():
            if item.name.lower() == "cefviewwing.exe":
                selected.append((item.name, int(item.pid)))
    return selected


def _summarize(records: list[dict[str, object]]) -> dict[str, object]:
    sendmsg: list[dict[str, object]] = []
    seen_sendmsg: set[str] = set()
    for record in records:
        if record.get("event") != "sendmsg_call" or record.get("phase") != "leave":
            continue
        if "ParseJson" not in str(record.get("function") or ""):
            continue
        decoded = record.get("decoded")
        if not isinstance(decoded, dict):
            continue
        key = f"{decoded.get('message_id')}:{decoded.get('message_type')}:{decoded.get('msg_len')}"
        if key in seen_sendmsg:
            continue
        seen_sendmsg.add(key)
        item = {
            "message_id": decoded.get("message_id"),
            "message_type": decoded.get("message_type"),
            "message_type_hint": decoded.get("message_type_hint"),
            "session_type": decoded.get("session_type"),
            "session_type_name": decoded.get("session_type_name"),
            "sender_id": decoded.get("sender_id"),
            "receiver_id": decoded.get("receiver_id"),
            "msg_len": decoded.get("msg_len"),
            "attachment": decoded.get("attachment"),
            "json": record.get("json"),
            "snapshot_file": record.get("snapshot_file"),
            "pid": record.get("pid"),
            "process_name": record.get("process_name"),
        }
        # JSON is captured on enter; pair nearest enter with same this_pointer.
        this_pointer = record.get("this_pointer")
        for previous in reversed(records):
            if (
                previous.get("event") == "sendmsg_call"
                and previous.get("phase") == "enter"
                and "ParseJson" in str(previous.get("function") or "")
                and previous.get("this_pointer") == this_pointer
            ):
                item["json"] = previous.get("json")
                break
        sendmsg.append(item)

    def collect(event_name: str) -> list[dict[str, object]]:
        return [item for item in records if item.get("event") == event_name]

    winhttp = collect("winhttp")
    qt_network = collect("qt_network")
    media_open = collect("media_open")
    file_meta = collect("file_meta_call")
    command61 = collect("command61")
    upload_progress = collect("qt_upload_progress")
    upload_requests = collect("upload_http_request")
    upload_responses = collect("upload_http_response")
    multipart_parts = collect("http_multipart_part")
    reply_created = collect("upload_reply_created")
    reply_finished = collect("qt_reply_finished")

    urls: list[str] = []
    for item in winhttp:
        server = item.get("server")
        object_name = item.get("object_name")
        verb = item.get("verb")
        if isinstance(server, str) and isinstance(object_name, str):
            urls.append(f"{verb or '?'} https://{server}{object_name}")
    for item in qt_network:
        url = item.get("url")
        if isinstance(url, dict) and isinstance(url.get("text"), str):
            urls.append(url["text"])

    return {
        "sendmsg": sendmsg,
        "winhttp_count": len(winhttp),
        "qt_network_count": len(qt_network),
        "media_open_count": len(media_open),
        "file_meta_count": len(file_meta),
        "command61_count": len(command61),
        "upload_progress_count": len(upload_progress),
        "upload_http_request_count": len(upload_requests),
        "upload_http_response_count": len(upload_responses),
        "upload_reply_created_count": len(reply_created),
        "qt_reply_finished_count": len(reply_finished),
        "http_multipart_part_count": len(multipart_parts),
        "upload_http_requests": upload_requests,
        "upload_http_responses": upload_responses,
        "http_multipart_parts": multipart_parts,
        "url_candidates": urls,
        "media_open_paths": [item.get("path") for item in media_open if item.get("path")],
        "file_meta_attachments": [
            item.get("attachment")
            for item in file_meta
            if isinstance(item.get("attachment"), dict) and item["attachment"].get("ok")
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration", type=float, default=180.0, help="采集窗口秒数，默认 180")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--skip-log", action="store_true", help="不旁路读取客户端日志")
    parser.add_argument(
        "--no-cef",
        action="store_true",
        help="不附加 CefViewWing.exe（默认会附加全部 CEF 子进程）",
    )
    args = parser.parse_args()
    if args.duration <= 0:
        parser.error("--duration 必须大于零")

    output = (
        args.output or ROOT / "research-output" / f"image-send-{datetime.now():%Y%m%d-%H%M%S}.json"
    ).resolve()
    research = (ROOT / "research-output").resolve()
    if research not in output.parents:
        parser.error("输出必须位于 research-output")
    output.parent.mkdir(parents=True, exist_ok=True)

    log_path: Path | None = None
    log_offset = 0
    log_events: list[dict[str, object]] = []
    log_urls: list[str] = []
    log_tokenish_lines: list[str] = []
    if not args.skip_log:
        log_path = _current_log_path()
        if not log_path.is_file():
            raise RuntimeError(f"当前 eIM 日志不存在：{log_path}")
        log_offset = log_path.stat().st_size

    device = frida.get_local_device()
    targets = _target_processes(device, attach_cef=not args.no_cef)
    source = SCRIPT.read_text(encoding="utf-8")
    records: list[dict[str, object]] = []
    errors: list[str] = []
    snapshots: list[str] = []
    sequence = 0
    sessions: list[tuple[str, int, frida.core.Session, frida.core.Script]] = []

    def on_message(message: dict[str, object], data: bytes | None) -> None:
        nonlocal sequence
        if message.get("type") == "error":
            detail = str(message.get("stack") or message)
            errors.append(detail)
            print(json.dumps({"event": "frida_error", "detail": detail}, ensure_ascii=False), flush=True)
            return
        if message.get("type") != "send" or not isinstance(message.get("payload"), dict):
            return
        payload = {str(key): value for key, value in message["payload"].items()}
        if data:
            sequence += 1
            snapshot = output.with_name(f"{output.stem}-{sequence:04d}.bin")
            snapshot.write_bytes(data)
            payload["snapshot_file"] = str(snapshot)
            payload["snapshot_sha256"] = hashlib.sha256(data).hexdigest()
            snapshots.append(str(snapshot))
        records.append(payload)
        print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), flush=True)

    started = datetime.now().isoformat(timespec="seconds")
    stopped_early = False
    attach_errors: list[dict[str, object]] = []
    try:
        for name, pid in targets:
            try:
                session = device.attach(pid)
                script = session.create_script(source)
                script.on("message", on_message)
                script.load()
                sessions.append((name, pid, session, script))
            except Exception as exc:  # noqa: BLE001 - 研究探针需保留全部附加失败细节
                attach_errors.append({"process": name, "pid": pid, "error": str(exc)})
                print(
                    json.dumps(
                        {"event": "attach_error", "process": name, "pid": pid, "error": str(exc)},
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
        if not any(name.lower() == "eim.exe" for name, _pid, _session, _script in sessions):
            raise RuntimeError("未能附加 eIM.exe")

        print(
            json.dumps(
                {
                    "attached": [{"process": name, "pid": pid} for name, pid, _s, _sc in sessions],
                    "attach_errors": attach_errors,
                    "duration": args.duration,
                    "login": _login_state(),
                    "log_path": str(log_path) if log_path else None,
                    "log_offset": log_offset,
                    "started_at": started,
                    "probe": "capture_image_send",
                    "read_only": True,
                    "instruction": "请在窗口内向私聊刘俊霖手动发送 1 张图片；探针不会自动发送",
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            flush=True,
        )
        try:
            time.sleep(args.duration)
        except KeyboardInterrupt:
            stopped_early = True
            print(json.dumps({"event": "stopped_early"}, ensure_ascii=False), flush=True)
    finally:
        for _name, _pid, session, script in reversed(sessions):
            try:
                script.unload()
            except Exception:  # noqa: BLE001
                pass
            try:
                session.detach()
            except Exception:  # noqa: BLE001
                pass

    if log_path is not None:
        delta, end_offset = _read_log_delta(log_path, log_offset)
        for match in BUILD_PATTERN.finditer(delta):
            log_events.append({"event": "buildSendMsgReq", "message_id": match.group(1)})
        for match in ACK_PATTERN.finditer(delta):
            log_events.append(
                {"event": "SendMsgAck", "message_id": match.group(1), "result": int(match.group(2))}
            )
        log_urls = sorted(set(URL_PATTERN.findall(delta)))
        for line in delta.splitlines():
            if TOKENISH_PATTERN.search(line):
                log_tokenish_lines.append(line[:2000])
        print(
            json.dumps(
                {
                    "event": "log_delta",
                    "log_path": str(log_path),
                    "bytes": end_offset - log_offset,
                    "build_count": sum(1 for item in log_events if item["event"] == "buildSendMsgReq"),
                    "ack_count": sum(1 for item in log_events if item["event"] == "SendMsgAck"),
                    "url_count": len(log_urls),
                    "tokenish_line_count": len(log_tokenish_lines),
                },
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            flush=True,
        )

    summary = _summarize(records)
    result = {
        "status": "ok" if not errors else "error",
        "probe": "capture_image_send",
        "read_only": True,
        "started_at": started,
        "duration": args.duration,
        "stopped_early": stopped_early,
        "attached": [{"process": name, "pid": pid} for name, pid, _s, _sc in sessions],
        "attach_errors": attach_errors,
        "record_count": len(records),
        "summary": summary,
        "log_path": str(log_path) if log_path else None,
        "log_offset": log_offset,
        "log_events": log_events,
        "log_urls": log_urls,
        "log_tokenish_lines": log_tokenish_lines,
        "snapshots": snapshots,
        "records": records,
        "errors": errors,
        "acceptance": {
            "target_session": "私聊 刘俊霖（人工确认）",
            "required": [
                "客户端会话可见图片发送成功",
                "ParseJson leave 出现 message_type=1 且 attachment_ok",
                "同一 message_id 唯一 buildSendMsgReq + SendMsgAck result:0",
                "尽量同时出现上传 URL（WinHTTP/Qt/日志）或 file_token 生成前事件",
            ],
        },
    }
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "output": str(output),
                "record_count": len(records),
                "sendmsg_count": len(summary["sendmsg"]),
                "winhttp_count": summary["winhttp_count"],
                "qt_network_count": summary["qt_network_count"],
                "media_open_count": summary["media_open_count"],
                "url_candidate_count": len(summary["url_candidates"]),
                "upload_request_count": summary["upload_http_request_count"],
                "upload_response_count": summary["upload_http_response_count"],
                "multipart_part_count": summary["http_multipart_part_count"],
                "reply_finished_count": summary["qt_reply_finished_count"],
                "log_url_count": len(log_urls),
                "error_count": len(errors),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
