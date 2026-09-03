"""通过 eIM 外部协议管道打开授权会话，再以 UIA 验证文本发送回执。"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

from pywinauto import Desktop

from probe_forward_protocol import (
    _assert_logged_in,
    _eim_pid,
    _protocol_url_with_parameters,
    _send_protocol_pipe,
    _target_receiver,
    _windows_for_pid,
)


AUTHORIZED_TARGETS = {
    "personal": {"陈明旺", "刘玉琨"},
    "group": {"杂多"},
}
INPUT_AUTOMATION_ID = (
    "MainWindow.widget_bg.widget_main.widget_right.stackedWidget_content.page_body."
    "widget_body.widget_sessionWin.stackedWidget_win.page_msg.stackedWidget_Msg."
    "SingleImWin.widget_session_bg.widget_body.widget_leftPanel.widget_DisplayParent."
    "widget_input.MsgInputWidget.stackedWidget.page_input_widget.horizontalWidget."
    "widget_2.widget_30.scrollArea_edit.qt_scrollarea_viewport.scrollAreaWidgetContents."
    "MsgInputEditText.textEdit"
)
SEND_AUTOMATION_ID = (
    "MainWindow.widget_bg.widget_main.widget_right.stackedWidget_content.page_body."
    "widget_body.widget_sessionWin.stackedWidget_win.page_msg.stackedWidget_Msg."
    "SingleImWin.widget_session_bg.widget_body.widget_leftPanel.widget_DisplayParent."
    "widget_input.MsgInputWidget.stackedWidget.page_input_widget.horizontalWidget."
    "widget_2.widget_31.widget_32.widget_send.pushButton_send"
)


def _find_controls(pid: int, timeout: float):
    desktop = Desktop(backend="uia")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for handle, details in _windows_for_pid(pid).items():
            if not details["visible"]:
                continue
            try:
                window = desktop.window(handle=handle)
                input_box = window.child_window(auto_id=INPUT_AUTOMATION_ID, control_type="Edit").wrapper_object()
                send_button = window.child_window(auto_id=SEND_AUTOMATION_ID, control_type="Button").wrapper_object()
                if input_box.is_visible() and send_button.is_visible() and send_button.is_enabled():
                    return input_box, send_button
            except Exception:
                continue
        time.sleep(0.2)
    raise RuntimeError("MESSAGE_INPUT_NOT_FOUND")


def _log_result(log_path: Path, offset: int) -> dict[str, object]:
    with log_path.open("rb") as handle:
        handle.seek(offset)
        new_log = handle.read().decode("gb18030", errors="replace")
    return {
        "build_send_msg_req_count": new_log.count("buildSendMsgReq"),
        "send_msg_ack_count": new_log.count("parseSendMsgAck"),
        "send_msg_ack_result_0": bool(re.search(r"SendMsgAck.*result:\s*0", new_log)),
        "client_warning_count": new_log.count(" WARN["),
        "client_error_count": new_log.count(" ERROR["),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target-kind", choices=("personal", "group"), required=True)
    parser.add_argument("--target-name", required=True)
    parser.add_argument("--content", required=True)
    parser.add_argument("--wait", type=float, default=5.0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.target_name not in AUTHORIZED_TARGETS[args.target_kind]:
        raise RuntimeError("TARGET_NOT_AUTHORIZED")
    if not args.content.strip():
        raise RuntimeError("EMPTY_CONTENT")
    if args.wait <= 0:
        raise RuntimeError("INVALID_WAIT")

    # The protocol key is a client-binary constant confirmed by EhomeCryptoBase logs.
    os.environ.setdefault("EIM_PROTOCOL_KEY_MATERIAL", "eIMEhomePC@")
    pid = _eim_pid()
    from nanhang_history.snapshot import discover_account_root

    account_root = discover_account_root()
    log_path = account_root.parent / "log" / f"{datetime.now():%Y%m%d}.log"
    initial_log = log_path.read_text(encoding="gb18030", errors="replace")
    _assert_logged_in(initial_log)
    receiver = _target_receiver(account_root, args.target_kind, args.target_name)
    business_type = 7 if args.target_kind == "personal" else 8
    protocol_url = _protocol_url_with_parameters(
        business_type,
        {"receiver": receiver, "msgType": 0},
    )
    log_offset = log_path.stat().st_size
    protocol_write_bytes = _send_protocol_pipe(protocol_url)
    input_box, send_button = _find_controls(pid, args.wait)

    result = {
        "target_kind": args.target_kind,
        "target_name": args.target_name,
        "content_length": len(args.content),
        "protocol_transport": "com.csair.ehome.protocal",
        "protocol_write_bytes": protocol_write_bytes,
        "input_automation_id": "MsgInputEditText.textEdit",
        "send_automation_id": "pushButton_send",
        "dry_run": args.dry_run,
    }
    if args.dry_run:
        result["controls_ready"] = True
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0

    input_box.set_focus()
    input_box.set_edit_text(args.content)
    if input_box.window_text() != args.content:
        raise RuntimeError("INPUT_WRITE_VERIFICATION_FAILED")
    send_button.click()
    time.sleep(args.wait)
    result["log"] = _log_result(log_path, log_offset)
    result["sent"] = result["log"]["send_msg_ack_result_0"]
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0 if result["sent"] else 4


if __name__ == "__main__":
    raise SystemExit(main())
