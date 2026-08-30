"""Summarize eIM login-envelope structure without printing envelope bytes."""

import argparse
import json
from pathlib import Path

from summarize_im_tcp_capture import (
    application_frames,
    read_segments,
    unique_payload_segments,
)


class LoginAnalysisError(RuntimeError):
    pass


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="External .pcapng capture")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--local-address")
    parser.add_argument("--remote-address")
    parser.add_argument("--envelope-bytes", type=int, default=128)
    parser.add_argument(
        "--inner-overhead",
        type=int,
        default=0,
        help="Optional bytes preceding the protocol struct inside encrypted plaintext",
    )
    parser.add_argument(
        "--known-formal-struct-bytes",
        type=int,
        help="Optional independently measured _Login_v2 length",
    )
    return parser.parse_args()


def common_prefix_length(values):
    if not values:
        return 0
    limit = min(map(len, values))
    for index in range(limit):
        if len({value[index] for value in values}) != 1:
            return index
    return limit


def login_frames(args):
    _, segments = read_segments(
        args.capture.resolve(),
        args.port,
        args.local_address,
        args.remote_address,
    )
    result = []
    for segment in unique_payload_segments(segments):
        frames, _ = application_frames(segment["payload"])
        for frame in frames:
            if segment["direction"] == "outbound" and frame["opcode"] == 0x65:
                result.append(frame)
    return result


def main():
    args = parse_args()
    try:
        capture = args.capture.resolve()
        if not capture.is_file() or capture.suffix.casefold() != ".pcapng":
            raise LoginAnalysisError(f"Capture is not an external pcapng file: {capture}")
        if args.envelope_bytes < 1:
            raise LoginAnalysisError("--envelope-bytes must be positive")
        if args.inner_overhead < 0:
            raise LoginAnalysisError("--inner-overhead cannot be negative")

        frames = login_frames(args)
        if not frames:
            raise LoginAnalysisError("No outbound 0x65 login frames were found")

        envelopes = []
        records = []
        for index, frame in enumerate(frames):
            if frame["login_envelope_bytes"] != args.envelope_bytes:
                raise LoginAnalysisError(
                    f"Login frame {index} does not use the requested envelope length"
                )
            envelope = frame["bytes"][5 : 5 + args.envelope_bytes]
            remainder = frame["plaintext_remainder"]
            clear_length = frame["plaintext_length"]
            struct_length = (
                clear_length - args.inner_overhead if clear_length is not None else None
            )
            records.append(
                {
                    "index": index,
                    "opcode": frame["opcode"],
                    "declared_length": frame["declared_length"],
                    "envelope_bytes": len(envelope),
                    "encrypted_body_bytes": frame["encrypted_length"],
                    "encrypted_body_block_aligned": frame["block_aligned"],
                    "plaintext_remainder": remainder,
                    "plaintext_bytes": clear_length,
                    "candidate_struct_bytes": struct_length,
                }
            )
            envelopes.append(envelope)

        formal = max(records, key=lambda item: item["declared_length"])
        known_match = None
        if args.known_formal_struct_bytes is not None:
            known_match = (
                formal["candidate_struct_bytes"] == args.known_formal_struct_bytes
            )
        summary = {
            "capture": str(capture),
            "login_frames": len(records),
            "common_envelope_prefix_bytes": common_prefix_length(envelopes),
            "envelopes_identical_within_connection": all(
                value == envelopes[0] for value in envelopes[1:]
            ),
            "formal_struct_length_matches_known": known_match,
            "frames": records,
        }
        print(
            "EIM_LOGIN_ENVELOPE "
            + json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
        )
    except (LoginAnalysisError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
