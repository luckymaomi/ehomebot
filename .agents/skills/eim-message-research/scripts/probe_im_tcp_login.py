"""Validate the current eIM reconnect flow on a freshly allocated IM service."""

import argparse
import json
import socket
from pathlib import Path

from eim_runtime import EimRuntimeError, LOGOUT_MESSAGE, configured_path, logged_in_eim
from eim_http_envelope import (
    EimHttpError,
    configured_http_public_key,
    post_enveloped_json,
)
from im_tcp_protocol import (
    build_login_frame,
    configured_im_public_key,
    generate_session_key,
    select_login_command,
)
from summarize_im_tcp_capture import (
    application_frames,
    read_segments,
    unique_payload_segments,
)


DEFAULT_SERVICE_URL = (
    "https://ehm.csair.com/login-im-service/imService/getOneImService"
)
class ProbeError(RuntimeError):
    pass


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--local-address")
    parser.add_argument("--remote-address")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--service-url", default=DEFAULT_SERVICE_URL)
    parser.add_argument("--timeout", type=float, default=10.0)
    return parser.parse_args()


def assert_eim_logged_in():
    logged_in_eim()


def capture_context(args):
    capture = args.capture.resolve()
    if not capture.is_file() or capture.suffix.casefold() != ".pcapng":
        raise ProbeError(f"Capture is not an external pcapng file: {capture}")
    _, segments = read_segments(
        capture,
        args.port,
        args.local_address,
        args.remote_address,
    )
    segments = unique_payload_segments(segments)
    login_frames = []
    for segment in segments:
        parsed, _ = application_frames(segment["payload"])
        if segment["direction"] == "outbound":
            login_frames.extend(frame for frame in parsed if frame["opcode"] == 0x65)
    if not login_frames:
        raise ProbeError("Capture does not contain a complete outbound login exchange")
    return capture, login_frames


def decrypt_login_templates(frames, modulus, exponent):
    try:
        history = select_login_command(frames, 0x0469, modulus, exponent)
        formal = select_login_command(frames, 0x03FD, modulus, exponent)
    except RuntimeError as error:
        raise ProbeError(str(error)) from error
    return [(history[2], history[3]), (formal[2], formal[3])]


def fixed_string(payload, length_offset, value_offset, capacity, field):
    length = payload[length_offset]
    if length > capacity:
        raise ProbeError(f"{field} length exceeds its fixed capacity")
    try:
        return payload[value_offset : value_offset + length].decode("utf-8")
    except UnicodeDecodeError as error:
        raise ProbeError(f"{field} is not valid UTF-8") from error


def current_login_context(templates):
    history_payload = templates[0][1]["payload"]
    formal_payload = templates[1][1]["payload"]
    if len(formal_payload) != 647:
        raise ProbeError(f"Unexpected _Login_v2 length: {len(formal_payload)}")
    try:
        history = json.loads(history_payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ProbeError("History-login template is not valid UTF-8 JSON") from error
    user_code = fixed_string(formal_payload, 20, 21, 32, "userCode")
    ehome_token = fixed_string(formal_payload, 53, 54, 255, "ehomeToken")
    mac_address = fixed_string(formal_payload, 310, 311, 64, "MACAddr")
    app_version = formal_payload[:20].split(b"\0", 1)[0].decode("ascii")
    device_os = formal_payload[631:647].split(b"\0", 1)[0].decode("ascii")
    if str(history.get("account")) != user_code:
        raise ProbeError("History and formal login templates belong to different accounts")
    required_history = {"appVersion", "cpuType", "osType", "osVersion"}
    if not required_history.issubset(history):
        raise ProbeError("History-login template is missing service-discovery fields")
    authentication = {
        "deviceId": mac_address,
        "ssotoken": ehome_token,
        "type": "pc",
        "username": user_code,
    }
    business = {
        "appVersion": app_version,
        "cpuType": history["cpuType"],
        "deviceOs": device_os,
        "osType": history["osType"],
        "osVersion": history["osVersion"],
    }
    return authentication, business


def allocate_service(args, authentication, business):
    public_key = configured_http_public_key(configured_path(args.config))
    service = post_enveloped_json(
        args.service_url,
        authentication,
        business,
        public_key,
        timeout=args.timeout,
    )
    host = service.get("host")
    port = service.get("port")
    if not isinstance(host, str) or not host or not isinstance(port, int):
        raise ProbeError("Service discovery did not return a valid host and port")
    if not 1 <= port <= 65535:
        raise ProbeError("Service discovery returned an out-of-range port")
    reported_interval = service.get("isinterval")
    if reported_interval is not None and not isinstance(reported_interval, int):
        raise ProbeError("Service discovery returned an invalid interval field")
    return (host, port), reported_interval


def recv_exact(connection, length):
    chunks = []
    remaining = length
    while remaining:
        chunk = connection.recv(remaining)
        if not chunk:
            raise ProbeError("IM server closed the connection during login")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def recv_frame(connection):
    prefix = recv_exact(connection, 5)
    declared_length = int.from_bytes(prefix[1:5], "big")
    if prefix[0] == 0x63:
        if declared_length < 1 or declared_length > 4096:
            raise ProbeError(
                f"IM server returned an invalid public-key length: {declared_length}"
            )
        return prefix + recv_exact(connection, declared_length)
    if declared_length < 6 or declared_length > 16 * 1024 * 1024:
        raise ProbeError(f"IM server returned an invalid frame length: {declared_length}")
    return prefix + recv_exact(connection, declared_length - 5)


def recv_command(connection, session_key, expected_command):
    skipped = []
    for _ in range(10):
        raw = recv_frame(connection)
        if raw[0] == 0x63:
            announcement = raw[5:]
            if len(announcement) != int.from_bytes(raw[1:5], "big") or not announcement.isdigit():
                raise ProbeError("IM server public-key announcement is invalid")
            skipped.append("opcode=0x63")
            continue
        frames, consumed = application_frames(raw)
        if consumed != len(raw) or len(frames) != 1:
            raise ProbeError("IM server response does not contain one complete frame")
        frame = frames[0]
        if frame["plaintext_length"] is None or not frame["block_aligned"]:
            raise ProbeError(
                "IM server response has an unsupported encrypted layout: "
                f"opcode=0x{frame['opcode']:02x}, "
                f"declared_length={frame['declared_length']}, "
                f"header_value={frame['header_value']}, "
                f"encrypted_length={frame['encrypted_length']}, "
                f"frame_hex={raw.hex()}"
            )
        ciphertext = frame["bytes"][frame["ciphertext_offset"] :]
        plaintext = decrypt_blocks(ciphertext, frame["plaintext_length"], session_key)
        command = parse_command_head(plaintext)
        if command["command"] == expected_command:
            return frame, command, skipped
        skipped.append(f"0x{command['command']:04x}")
    raise ProbeError(f"Expected command 0x{expected_command:04x} was not received")


def main():
    args = parse_args()
    phase = "initialization"
    try:
        assert_eim_logged_in()
        phase = "capture-parse"
        capture, login_frames = capture_context(args)
        modulus, exponent = configured_im_public_key(configured_path(args.config))
        templates = decrypt_login_templates(login_frames, modulus, exponent)
        authentication, business = current_login_context(templates)
        phase = "service-discovery"
        endpoint, reported_interval = allocate_service(args, authentication, business)
        print(f"EIM_TCP_LOGIN_ENDPOINT {endpoint[0]}:{endpoint[1]}", flush=True)
        session_key = generate_session_key()
        request = build_login_frame(
            templates[1][0],
            session_key,
            modulus,
            exponent,
        )
        phase = "formal-login"
        with socket.create_connection(endpoint, timeout=args.timeout) as connection:
            connection.settimeout(args.timeout)
            assert_eim_logged_in()
            connection.sendall(request)
            _, formal_ack, second_skipped = recv_command(connection, session_key, 0x0016)
            assert_eim_logged_in()
        assert_eim_logged_in()
        summary = {
            "status": "completed",
            "capture": str(capture),
            "endpoint": f"{endpoint[0]}:{endpoint[1]}",
            "service_discovery": {
                "route": "getOneImService",
                "reported_interval": reported_interval,
            },
            "formal_login": {
                "request_command": "0x03fd",
                "ack_command": "0x0016",
                "ack_payload_bytes": len(formal_ack["payload"]),
                "skipped_commands": second_skipped,
            },
        }
        print("EIM_TCP_LOGIN_PROBE " + json.dumps(summary, ensure_ascii=False, separators=(",", ":")))
    except EimHttpError as error:
        if error.status_code == 401:
            print(LOGOUT_MESSAGE)
            raise SystemExit(2) from error
        assert_eim_logged_in()
        raise SystemExit(str(error)) from error
    except (ProbeError, EimRuntimeError, OSError, ValueError, socket.timeout) as error:
        assert_eim_logged_in()
        raise SystemExit(f"{phase}: {error}") from error


if __name__ == "__main__":
    main()
