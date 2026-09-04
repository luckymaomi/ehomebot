from __future__ import annotations

import argparse
import base64
import ctypes
from ctypes import wintypes
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7
REPO_ROOT = next(
    parent
    for parent in Path(__file__).resolve().parents
    if (parent / "src" / "nanhang_history").is_dir()
)
sys.path.insert(0, str(REPO_ROOT / "src"))

from nanhang_history.snapshot import connect_snapshot, discover_account_root  # noqa: E402


def _windows_for_pid(pid: int) -> dict[int, dict[str, object]]:
    user32 = ctypes.windll.user32
    result: dict[int, dict[str, object]] = {}
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def collect(hwnd, _lparam):
        window_pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
        if window_pid.value != pid:
            return True
        title_length = user32.GetWindowTextLengthW(hwnd)
        title_buffer = ctypes.create_unicode_buffer(title_length + 1)
        user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
        class_buffer = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buffer, len(class_buffer))
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        title = title_buffer.value
        result[int(hwnd)] = {
            "class": class_buffer.value,
            "visible": bool(user32.IsWindowVisible(hwnd)),
            "iconic": bool(user32.IsIconic(hwnd)),
            "rect": [rect.left, rect.top, rect.right, rect.bottom],
            "title_length": len(title),
            "title_hash": hashlib.sha256(title.encode("utf-8")).hexdigest()[:12],
        }
        return True

    user32.EnumWindows(callback_type(collect), 0)
    return result


def _eim_pid() -> int:
    completed = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq eIM.exe", "/FO", "CSV", "/NH"],
        check=True,
        capture_output=True,
        text=True,
        encoding="gb18030",
    )
    candidates = []
    for line in completed.stdout.splitlines():
        match = re.match(r'"eIM\.exe","(\d+)"', line, re.IGNORECASE)
        if match:
            candidates.append(int(match.group(1)))
    if len(candidates) != 1:
        raise RuntimeError(f"expected one eIM.exe process, found {len(candidates)}")
    return candidates[0]


def _assert_logged_in(log_text: str) -> None:
    lowered = log_text.lower()
    online_markers = [
        lowered.rfind("ehome login success"),
        lowered.rfind("one key login success"),
        lowered.rfind("had login:1"),
        lowered.rfind("is online"),
    ]
    offline_markers = [
        lowered.rfind("had login:0"),
        lowered.rfind("logout success"),
        lowered.rfind("is offline"),
    ]
    latest_online = max(online_markers)
    latest_offline = max(offline_markers)
    if latest_offline >= 0 and latest_offline > latest_online:
        raise RuntimeError("LOGIN_LOST")
    if latest_online < 0:
        raise RuntimeError("LOGIN_STATE_UNCONFIRMED")


def _target_receiver(account_root: Path, kind: str, target_name: str) -> str:
    contact = connect_snapshot(account_root / "db" / "contact.db")
    try:
        if kind == "personal":
            rows = contact.execute(
                "SELECT ucode FROM t_emps WHERE name = ? AND ucode IS NOT NULL",
                (target_name,),
            ).fetchall()
        else:
            rows = contact.execute(
                "SELECT sid_ FROM t_session WHERE type = 1 AND title = ? ORDER BY utime DESC",
                (target_name,),
            ).fetchall()
        if len(rows) != 1:
            raise RuntimeError(f"expected one {kind} target, found {len(rows)}")
        return str(rows[0][0])
    finally:
        contact.close()


def _protocol_url(business_type: int, receiver: str) -> str:
    return _protocol_url_with_parameters(
        business_type,
        {"receiver": receiver, "msgType": 0, "content": ""},
    )


def _protocol_url_with_parameters(
    business_type: int, business_parameters: dict[str, object]
) -> str:
    request = {
        "appID": "EhomePC",
        "appName": "南航e家",
        "businessType": business_type,
        "environment": "product",
        "loginUser": "",
        "urlType": 2,
        "businessParameter": business_parameters,
    }
    plaintext = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    key_material = os.environ.get("EIM_PROTOCOL_KEY_MATERIAL")
    if not key_material:
        raise RuntimeError("EIM_PROTOCOL_KEY_MATERIAL is required")
    key = hashlib.md5(key_material.encode("utf-8")).digest()
    padder = PKCS7(128).padder()
    padded = padder.update(plaintext) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    encrypted = encryptor.update(padded) + encryptor.finalize()
    return "ehome:///" + base64.b64encode(b"EhomePC|" + encrypted).decode("ascii")


def _send_protocol_pipe(url: str) -> int:
    """Write the external-protocol URL directly to eIM's local protocol pipe."""

    kernel32 = ctypes.windll.kernel32
    pipe_path = r"\\.\pipe\com.csair.ehome.protocal"
    if not kernel32.WaitNamedPipeW(pipe_path, 750):
        raise OSError(ctypes.get_last_error(), "WaitNamedPipeW failed")
    handle = kernel32.CreateFileW(
        pipe_path,
        0x80000000 | 0x40000000,  # GENERIC_READ | GENERIC_WRITE
        0,
        None,
        3,  # OPEN_EXISTING
        0,
        None,
    )
    invalid_handle = ctypes.c_void_p(-1).value
    if handle == invalid_handle:
        raise OSError(ctypes.get_last_error(), "CreateFileW failed")
    payload = url.encode("utf-8")
    written = wintypes.DWORD()
    try:
        if not kernel32.WriteFile(handle, payload, len(payload), ctypes.byref(written), None):
            raise OSError(ctypes.get_last_error(), "WriteFile failed")
        return int(written.value)
    finally:
        kernel32.CloseHandle(handle)


def _extra_parameters(values: list[str]) -> dict[str, object]:
    result: dict[str, object] = {}
    for value in values:
        if "=" not in value:
            raise RuntimeError("each --extra value must use KEY=JSON")
        key, raw_value = value.split("=", 1)
        if not key or key in {"content", "msgType"}:
            raise RuntimeError(f"unsafe or reserved parameter: {key}")
        try:
            result[key] = json.loads(raw_value)
        except json.JSONDecodeError:
            result[key] = raw_value
    return result


def _uia_snapshot(handles: list[int], target_name: str) -> tuple[dict[str, object], list[dict[str, object]]]:
    from pywinauto import Desktop

    records: list[dict[str, object]] = []
    for handle in handles:
        try:
            descendants = Desktop(backend="uia").window(handle=handle).descendants()
        except Exception as error:  # pywinauto wraps backend-specific COM failures.
            records.append({"handle": handle, "inspection_error": type(error).__name__})
            continue
        for control in descendants:
            try:
                name = control.window_text()
                info = control.element_info
                selected = None
                try:
                    selected = bool(control.iface_selection_item.CurrentIsSelected)
                except Exception:
                    pass
                records.append(
                    {
                        "handle": handle,
                        "name": name,
                        "control_type": info.control_type,
                        "automation_id": info.automation_id,
                        "class_name": info.class_name,
                        "enabled": bool(info.enabled),
                        "visible": bool(info.visible),
                        "selected": selected,
                        "rectangle": [
                            info.rectangle.left,
                            info.rectangle.top,
                            info.rectangle.right,
                            info.rectangle.bottom,
                        ],
                    }
                )
            except Exception as error:
                records.append({"handle": handle, "inspection_error": type(error).__name__})
    matching = [record for record in records if record.get("name") == target_name]
    control_types = Counter(
        str(record["control_type"])
        for record in records
        if record.get("control_type")
    )
    return (
        {
            "controls": len(records),
            "control_types": dict(control_types),
            "target_named_controls": len(matching),
            "target_selected_controls": sum(record.get("selected") is True for record in matching),
            "inspection_errors": sum("inspection_error" in record for record in records),
        },
        records,
    )


def _close_windows(handles: list[int]) -> None:
    for handle in handles:
        title_length = ctypes.windll.user32.GetWindowTextLengthW(handle)
        title_buffer = ctypes.create_unicode_buffer(title_length + 1)
        ctypes.windll.user32.GetWindowTextW(handle, title_buffer, len(title_buffer))
        if title_buffer.value in {"转发", "提示"}:
            ctypes.windll.user32.PostMessageW(handle, 0x0010, 0, 0)


def _log_summary(new_log: str, business_type: int) -> dict[str, object]:
    functions = Counter(re.findall(r"\]\[([^:\]]+::[^:\]]+):\d+\]", new_log))
    return {
        "business_type_decrypted": f'\"businessType\":{business_type}' in new_log,
        "protocol_received": "eIMCustomProtocol::on_recvData" in new_log,
        "online": "eIMCustomProtocol::parseStorageData:509" in new_log and "is online" in new_log,
        "forward_mentions": len(re.findall("forward", new_log, re.IGNORECASE)),
        "show_session_mentions": new_log.count("eIMUIManager::ShowSession"),
        "send_request_mentions": new_log.count("buildSendMsgReq"),
        "send_ack_mentions": new_log.count("parseSendMsgAck"),
        "warning_mentions": new_log.count(" WARN["),
        "error_mentions": new_log.count(" ERROR["),
        "functions": dict(functions.most_common(30)),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--business-type", type=int, choices=(4, 7, 8, 10), required=True)
    parser.add_argument("--target-kind", choices=("personal", "group"), required=True)
    parser.add_argument("--target-name", required=True)
    parser.add_argument(
        "--receiver-key",
        choices=(
            "receiver",
            "receiverId",
            "receiverID",
            "receivers",
            "receiverIds",
            "userId",
            "sessionId",
        ),
        default="receiver",
    )
    parser.add_argument("--extra", action="append", default=[], metavar="KEY=JSON")
    parser.add_argument(
        "--content",
        default="",
        help="businessParameter.content；仅对授权目标使用短测试文本",
    )
    parser.add_argument(
        "--msg-type",
        default="0",
        help="businessParameter.msgType，按 JSON 解析，可传 0 或 \"0\"",
    )
    parser.add_argument("--wait", type=float, default=10.0)
    parser.add_argument("--transport", choices=("shell", "pipe"), default="shell")
    parser.add_argument("--inspect-uia", action="store_true")
    parser.add_argument("--close-new-windows", action="store_true")
    args = parser.parse_args()

    eim_pid = _eim_pid()
    account_root = discover_account_root()
    log_path = account_root.parent / "log" / f"{datetime.now():%Y%m%d}.log"
    initial_log = log_path.read_text(encoding="gb18030", errors="replace")
    _assert_logged_in(initial_log)
    receiver = _target_receiver(account_root, args.target_kind, args.target_name)
    try:
        msg_type = json.loads(args.msg_type)
    except json.JSONDecodeError:
        msg_type = args.msg_type
    parameters = {
        args.receiver_key: receiver,
        "msgType": msg_type,
        "content": args.content,
        **_extra_parameters(args.extra),
    }
    windows_before = _windows_for_pid(eim_pid)
    byte_offset = log_path.stat().st_size
    started_at = datetime.now().isoformat(timespec="seconds")

    protocol_url = _protocol_url_with_parameters(args.business_type, parameters)
    transport_write_bytes = None
    if args.transport == "pipe":
        transport_write_bytes = _send_protocol_pipe(protocol_url)
    else:
        os.startfile(protocol_url)
    time.sleep(args.wait)

    with log_path.open("rb") as handle:
        handle.seek(byte_offset)
        raw_new_log = handle.read()
    new_log = raw_new_log.decode("gb18030", errors="replace")
    artifact_stem = REPO_ROOT / "research-output" / (
        f"forward-{args.business_type}-{args.target_kind}-{datetime.now():%Y%m%d-%H%M%S}"
    )
    raw_log_path = artifact_stem.with_suffix(".log")
    raw_log_path.write_text(new_log, encoding="utf-8")
    windows_after = _windows_for_pid(eim_pid)
    new_handles = sorted(set(windows_after) - set(windows_before))
    changed_handles = sorted(
        handle
        for handle in set(windows_after) & set(windows_before)
        if windows_after[handle] != windows_before[handle]
    )
    artifacts = [str(raw_log_path)]
    uia_summary = None
    if args.inspect_uia:
        inspection_handles = sorted(set(new_handles + changed_handles))
        uia_summary, uia_records = _uia_snapshot(inspection_handles, args.target_name)
        uia_path = artifact_stem.with_suffix(".uia.json")
        uia_path.write_text(
            json.dumps(uia_records, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        artifacts.append(str(uia_path))
    result = {
        "started_at": started_at,
        "business_type": args.business_type,
        "target_kind": args.target_kind,
        "receiver_key": args.receiver_key,
        "receiver_length": len(receiver),
        "database_quick_check": "ok",
        "content_length": len(args.content),
        "msg_type": msg_type,
        "transport": args.transport,
        "transport_write_bytes": transport_write_bytes,
        "new_windows": {str(handle): windows_after[handle] for handle in new_handles},
        "changed_windows": {str(handle): windows_after[handle] for handle in changed_handles},
        "uia": uia_summary,
        "log": _log_summary(new_log, args.business_type),
        "extra_parameter_types": {
            key: type(value).__name__ for key, value in _extra_parameters(args.extra).items()
        },
        "artifacts": artifacts,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.close_new_windows:
        _close_windows(sorted(set(new_handles + changed_handles)))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as error:
        if str(error) == "LOGIN_LOST":
            print("LOGIN_LOST")
            raise SystemExit(23)
        raise
