"""Passively decrypt the active eIM TCP stream through Npcap."""

import argparse
import json
import socket
import tempfile
import time
from pathlib import Path

from decrypt_im_tcp_capture import decoded_send_message
from eim_runtime import EimRuntimeError, configured_path, logged_in_eim
from im_tcp_protocol import (
    ImProtocolError,
    configured_im_public_key,
    decrypt_blocks,
    parse_command_head,
    select_login_command,
)
from npcap_live import Npcap, NpcapError
from summarize_im_tcp_capture import (
    application_frames,
    parse_tcp_packet,
    read_segments,
    unique_payload_segments,
)


class WatchError(RuntimeError):
    pass


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("login_capture", type=Path)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--local-address", required=True)
    parser.add_argument("--remote-address", required=True)
    parser.add_argument("--device", required=True)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--seconds", type=float, default=0.0)
    return parser.parse_args()


def default_output():
    return Path(tempfile.gettempdir()) / f"eim-network-live-{time.time_ns()}.ndjson"


def assert_eim_logged_in():
    logged_in_eim()


def session_key_from_capture(args):
    capture = args.login_capture.resolve()
    if not capture.is_file() or capture.suffix.casefold() != ".pcapng":
        raise WatchError(f"Login capture is invalid: {capture}")
    modulus, exponent = configured_im_public_key(configured_path(args.config))
    _, segments = read_segments(
        capture,
        args.port,
        args.local_address,
        args.remote_address,
    )
    login_frames = [
        frame
        for segment in unique_payload_segments(segments)
        if segment["direction"] == "outbound"
        for frame in application_frames(segment["payload"])[0]
        if frame["opcode"] == 0x65
    ]
    if not login_frames:
        raise WatchError("Login capture does not match the active eIM connection")
    try:
        _, session_key, _, _ = select_login_command(
            login_frames, 0x03FD, modulus, exponent
        )
    except ImProtocolError as error:
        raise WatchError(str(error)) from error
    return capture, session_key


class TcpAssembler:
    def __init__(self):
        self.next_sequence = None
        self.pending = {}
        self.buffer = b""

    def add(self, sequence, payload):
        if not payload:
            return []
        if self.next_sequence is None:
            self.next_sequence = sequence
        if sequence < self.next_sequence:
            overlap = self.next_sequence - sequence
            if overlap >= len(payload):
                return []
            payload = payload[overlap:]
            sequence = self.next_sequence
        self.pending.setdefault(sequence, payload)
        while self.next_sequence in self.pending:
            part = self.pending.pop(self.next_sequence)
            self.buffer += part
            self.next_sequence += len(part)

        frames = []
        while len(self.buffer) >= 5:
            declared_length = int.from_bytes(self.buffer[1:5], "big")
            if declared_length < 6 or declared_length > 16 * 1024 * 1024:
                raise WatchError("Live TCP stream lost eIM frame alignment")
            if len(self.buffer) < declared_length:
                break
            frames.append(self.buffer[:declared_length])
            self.buffer = self.buffer[declared_length:]
        return frames


def decrypted_record(raw_frame, session_key, direction, timestamp):
    frames, consumed = application_frames(raw_frame)
    if consumed != len(raw_frame) or len(frames) != 1:
        raise WatchError("Live payload is not one complete eIM frame")
    frame = frames[0]
    if frame["plaintext_length"] is None or not frame["block_aligned"]:
        raise WatchError("Live eIM frame uses an unsupported encrypted layout")
    ciphertext = frame["bytes"][frame["ciphertext_offset"] :]
    plaintext = decrypt_blocks(ciphertext, frame["plaintext_length"], session_key)
    command = parse_command_head(plaintext)
    record = {
        "captured_at": timestamp,
        "direction": direction,
        "opcode": f"0x{frame['opcode']:02x}",
        "command": f"0x{command['command']:04x}",
        "sequence": command["sequence"],
        "payload_bytes": len(command["payload"]),
    }
    send_message = decoded_send_message(command)
    if send_message is not None:
        record["send_message"] = send_message
    else:
        record["payload_hex"] = command["payload"].hex()
    return record


def endpoint_matches(packet, args):
    endpoints = {packet["source_ip"], packet["destination_ip"]}
    return (
        args.local_address in endpoints
        and args.remote_address in endpoints
        and args.port in (packet["source_port"], packet["destination_port"])
    )


def main():
    args = parse_args()
    try:
        if not 1 <= args.port <= 65535:
            raise WatchError("TCP port is out of range")
        for value in (args.local_address, args.remote_address):
            socket.inet_pton(socket.AF_INET6 if ":" in value else socket.AF_INET, value)
        if args.seconds < 0 or args.seconds > 86400:
            raise WatchError("Capture duration is out of range")
        assert_eim_logged_in()
        capture, session_key = session_key_from_capture(args)
        output = args.output.resolve() if args.output else default_output().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + args.seconds if args.seconds else None
        assemblers = {"inbound": TcpAssembler(), "outbound": TcpAssembler()}
        seen_packets = set()
        records = 0
        last_login_check = 0.0
        print(f"EIM_NETWORK_OUTPUT {output}")
        with Npcap().open(args.device, f"tcp port {args.port}") as live:
            with output.open("w", encoding="utf-8", newline="\n") as stream:
                try:
                    while deadline is None or time.monotonic() < deadline:
                        now = time.monotonic()
                        if now - last_login_check >= 2.0:
                            assert_eim_logged_in()
                            last_login_check = now
                        captured = live.next_packet()
                        if captured is None:
                            continue
                        timestamp, raw_packet = captured
                        packet = parse_tcp_packet(raw_packet, live.link_type)
                        if (
                            packet is None
                            or not packet["payload"]
                            or not endpoint_matches(packet, args)
                        ):
                            continue
                        direction = (
                            "inbound" if packet["source_port"] == args.port else "outbound"
                        )
                        packet_key = (direction, packet["sequence"], packet["payload"])
                        if packet_key in seen_packets:
                            continue
                        seen_packets.add(packet_key)
                        frames = assemblers[direction].add(
                            packet["sequence"], packet["payload"]
                        )
                        for raw_frame in frames:
                            record = decrypted_record(
                                raw_frame, session_key, direction, timestamp
                            )
                            stream.write(
                                json.dumps(
                                    record, ensure_ascii=False, separators=(",", ":")
                                )
                                + "\n"
                            )
                            stream.flush()
                            records += 1
                            status = {
                                "records": records,
                                "direction": direction,
                                "command": record["command"],
                                "payload_bytes": record["payload_bytes"],
                            }
                            print(
                                "EIM_NETWORK_EVENT "
                                + json.dumps(status, separators=(",", ":"))
                            )
                except KeyboardInterrupt:
                    pass
        assert_eim_logged_in()
        print(
            "EIM_NETWORK_WATCH "
            + json.dumps(
                {
                    "status": "completed",
                    "login_capture": str(capture),
                    "output": str(output),
                    "records": records,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
    except (WatchError, EimRuntimeError, NpcapError, OSError, ValueError) as error:
        assert_eim_logged_in()
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
