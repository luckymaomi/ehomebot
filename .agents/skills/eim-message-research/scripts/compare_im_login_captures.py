"""Compare two external eIM login captures without printing envelope bytes."""

import argparse
import json
from pathlib import Path

from summarize_im_tcp_capture import (
    application_frames,
    read_segments,
    unique_payload_segments,
)


class ComparisonError(RuntimeError):
    pass


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first_capture", type=Path)
    parser.add_argument("second_capture", type=Path)
    parser.add_argument("--first-port", type=int, required=True)
    parser.add_argument("--second-port", type=int, required=True)
    parser.add_argument("--local-address")
    parser.add_argument("--remote-address")
    return parser.parse_args()


def load_login_frames(path, port, local_address, remote_address):
    capture = path.resolve()
    if not capture.is_file() or capture.suffix.casefold() != ".pcapng":
        raise ComparisonError(f"Capture is not an external pcapng file: {capture}")
    _, segments = read_segments(capture, port, local_address, remote_address)
    frames = []
    for segment in unique_payload_segments(segments):
        parsed, _ = application_frames(segment["payload"])
        frames.extend(
            frame
            for frame in parsed
            if segment["direction"] == "outbound" and frame["opcode"] == 0x65
        )
    if not frames:
        raise ComparisonError(f"No outbound login frames found in {capture}")
    return capture, frames


def difference_ranges(left, right):
    positions = [index for index, values in enumerate(zip(left, right)) if values[0] != values[1]]
    if len(left) != len(right):
        positions.extend(range(min(len(left), len(right)), max(len(left), len(right))))
    ranges = []
    for position in positions:
        if ranges and position == ranges[-1][1] + 1:
            ranges[-1][1] = position
        else:
            ranges.append([position, position])
    return positions, ranges


def ciphertext_blocks(frame):
    value = frame["bytes"][frame["ciphertext_offset"] :]
    return [value[offset : offset + 16] for offset in range(0, len(value), 16)]


def main():
    args = parse_args()
    try:
        first_capture, first_frames = load_login_frames(
            args.first_capture,
            args.first_port,
            args.local_address,
            args.remote_address,
        )
        second_capture, second_frames = load_login_frames(
            args.second_capture,
            args.second_port,
            args.local_address,
            args.remote_address,
        )
        if len(first_frames) != len(second_frames):
            raise ComparisonError(
                "Login frame counts differ: "
                f"{len(first_frames)} versus {len(second_frames)}"
            )

        comparisons = []
        all_first_blocks = set()
        all_second_blocks = set()
        for index, (first, second) in enumerate(zip(first_frames, second_frames)):
            if first["login_envelope_bytes"] != second["login_envelope_bytes"]:
                raise ComparisonError(f"Login envelope lengths differ at frame {index}")
            envelope_bytes = first["login_envelope_bytes"]
            first_envelope = first["bytes"][5 : 5 + envelope_bytes]
            second_envelope = second["bytes"][5 : 5 + envelope_bytes]
            positions, ranges = difference_ranges(first_envelope, second_envelope)
            first_blocks = ciphertext_blocks(first)
            second_blocks = ciphertext_blocks(second)
            all_first_blocks.update(first_blocks)
            all_second_blocks.update(second_blocks)
            aligned_equal = sum(
                left == right for left, right in zip(first_blocks, second_blocks)
            )
            comparisons.append(
                {
                    "index": index,
                    "declared_lengths": [
                        first["declared_length"],
                        second["declared_length"],
                    ],
                    "envelope_bytes": envelope_bytes,
                    "envelope_different_bytes": len(positions),
                    "envelope_difference_ranges": ranges,
                    "plaintext_remainders": [
                        first["plaintext_remainder"],
                        second["plaintext_remainder"],
                    ],
                    "ciphertext_blocks": [len(first_blocks), len(second_blocks)],
                    "aligned_equal_ciphertext_blocks": aligned_equal,
                    "shared_ciphertext_blocks": len(set(first_blocks) & set(second_blocks)),
                }
            )
        summary = {
            "first_capture": str(first_capture),
            "second_capture": str(second_capture),
            "login_frames": len(first_frames),
            "comparisons": comparisons,
            "shared_ciphertext_blocks_across_login_bodies": len(
                all_first_blocks & all_second_blocks
            ),
        }
        print(
            "EIM_LOGIN_COMPARISON "
            + json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
        )
    except (ComparisonError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
