"""Decrypt an external eIM TCP capture using its login envelope."""

import argparse
import json
import tempfile
import time
from pathlib import Path

from eim_runtime import EimRuntimeError, configured_path
from im_tcp_protocol import (
    COMMAND_HEAD_BYTES,
    configured_im_public_key,
    decrypt_blocks,
    parse_command_head,
    select_login_command,
)
from summarize_im_tcp_capture import (
    application_frames,
    read_segments,
    unique_payload_segments,
)


class DecryptionError(RuntimeError):
    pass


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--local-address")
    parser.add_argument("--remote-address")
    parser.add_argument("--config", type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        help="NDJSON destination; defaults to the system temporary directory",
    )
    parser.add_argument(
        "--include-login-payload",
        action="store_true",
        help="Include decrypted login payloads, which contain authentication material",
    )
    return parser.parse_args()


def default_output():
    name = f"eim-im-plaintext-{time.time_ns()}.ndjson"
    return Path(tempfile.gettempdir()) / name


def decoded_send_message(command):
    if command["command"] != 0x003D or len(command["payload"]) < 0x40:
        return None
    body = command["payload"]
    message_length = int.from_bytes(body[0x3C:0x3E], "big")
    message_end = 0x3E + message_length
    if message_length < 11 or message_end + 2 > len(body) or body[message_end - 1] != 0:
        return None
    content = body[0x48 : message_end - 1]
    return {
        "sender_id": int.from_bytes(body[0x00:0x04], "big"),
        "sender_role_id": int.from_bytes(body[0x05:0x09], "big"),
        "receiver_id": int.from_bytes(body[0x0A:0x0E], "big"),
        "session_id": body[0x0E:0x22].split(b"\0", 1)[0].decode("ascii", "replace"),
        "message_id": int.from_bytes(body[0x22:0x2A], "big"),
        "session_type": body[0x2A],
        "message_type": body[0x2B],
        "send_time": int.from_bytes(body[0x36:0x3A], "big"),
        "message_bytes": message_length,
        "text": content.decode("utf-8", "replace"),
        "is_at_message": body[message_end],
        "at_user_count": body[message_end + 1],
    }


def main():
    args = parse_args()
    try:
        capture = args.capture.resolve()
        if not capture.is_file() or capture.suffix.casefold() != ".pcapng":
            raise DecryptionError(f"Capture is not an external pcapng file: {capture}")
        output = args.output.resolve() if args.output else default_output().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        modulus, exponent = configured_im_public_key(configured_path(args.config))
        _, segments = read_segments(
            capture,
            args.port,
            args.local_address,
            args.remote_address,
        )
        segments = unique_payload_segments(segments)
        login_frames = [
            frame
            for segment in segments
            for frame in application_frames(segment["payload"])[0]
            if segment["direction"] == "outbound" and frame["opcode"] == 0x65
        ]
        if not login_frames:
            raise DecryptionError("Capture does not contain an outbound login frame")
        try:
            _, session_key, _, _ = select_login_command(
                login_frames, 0x03FD, modulus, exponent
            )
        except RuntimeError as error:
            raise DecryptionError(str(error)) from error

        records = 0
        commands = {}
        zero_padding_frames = 0
        with output.open("w", encoding="utf-8", newline="\n") as stream:
            for segment in segments:
                for frame in application_frames(segment["payload"])[0]:
                    if frame["plaintext_length"] is None or not frame["block_aligned"]:
                        continue
                    ciphertext = frame["bytes"][frame["ciphertext_offset"] :]
                    plaintext = decrypt_blocks(
                        ciphertext,
                        frame["plaintext_length"],
                        session_key,
                    )
                    zero_padding_frames += 1
                    command = parse_command_head(plaintext)
                    command_key = f"0x{command['command']:04x}"
                    commands[command_key] = commands.get(command_key, 0) + 1
                    record = {
                        "direction": segment["direction"],
                        "opcode": f"0x{frame['opcode']:02x}",
                        "plaintext_bytes": len(plaintext),
                        "command": command_key,
                        "sequence": command["sequence"],
                    }
                    send_message = decoded_send_message(command)
                    if send_message is not None:
                        record["send_message"] = send_message
                    elif frame["opcode"] != 0x65 or args.include_login_payload:
                        record["payload_hex"] = command["payload"].hex()
                        try:
                            record["payload_utf8"] = command["payload"].decode("utf-8")
                        except UnicodeDecodeError:
                            pass
                    stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
                    stream.flush()
                    records += 1
        summary = {
            "status": "completed",
            "capture": str(capture),
            "output": str(output),
            "records": records,
            "zero_padding_frames": zero_padding_frames,
            "commands": commands,
            "login_payload_included": args.include_login_payload,
        }
        print("EIM_TCP_DECRYPT " + json.dumps(summary, ensure_ascii=False, separators=(",", ":")))
    except (DecryptionError, EimRuntimeError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
