"""Score external key candidates against encrypted eIM TCP frames.

The script never prints candidate values, decrypted bytes, or expected values.
Raw captures and candidate sources must remain outside the repository.
"""

import argparse
import base64
import binascii
import hashlib
import json
import re
import struct
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from im_tcp_protocol import LOGIN_ENVELOPE_BYTES

from summarize_im_tcp_capture import (
    application_frames,
    read_segments,
    unique_payload_segments,
)


class AnalysisError(RuntimeError):
    pass


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="External .pcapng capture")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--local-address")
    parser.add_argument("--remote-address")
    parser.add_argument(
        "--ini",
        type=Path,
        action="append",
        default=[],
        help="External INI-like candidate source; values are not printed",
    )
    parser.add_argument(
        "--ini-key",
        action="append",
        default=[],
        help="Key to load from every --ini source",
    )
    parser.add_argument(
        "--all-ini-values",
        action="store_true",
        help="Load every non-empty assignment from each --ini source",
    )
    parser.add_argument(
        "--candidate-file",
        type=Path,
        action="append",
        default=[],
        help="External UTF-8 file containing one candidate per line",
    )
    parser.add_argument(
        "--login-prefix-candidates",
        action="store_true",
        help="Derive in-memory candidates from the 128-byte 0x65 login envelope",
    )
    parser.add_argument(
        "--expected-text",
        action="append",
        default=[],
        help="Expected plaintext used only for hit counts",
    )
    parser.add_argument(
        "--expected-integer",
        action="append",
        type=int,
        default=[],
        help="Expected non-negative integer used only for hit counts",
    )
    parser.add_argument(
        "--plaintext-remainder",
        action="append",
        type=lambda value: int(value, 0),
        default=[],
        help="Only score frames whose clear length has this remainder modulo 16",
    )
    parser.add_argument(
        "--cipher",
        action="append",
        choices=("AES", "SM4"),
        default=[],
        help="Block cipher to test; defaults to AES and SM4",
    )
    parser.add_argument("--top", type=int, default=20)
    return parser.parse_args()


def read_text(path):
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise AnalysisError(f"Cannot decode candidate source: {path}")


def login_prefix_candidates(args):
    _, segments = read_segments(
        args.capture.resolve(),
        args.port,
        args.local_address,
        args.remote_address,
    )
    prefixes = []
    for segment in unique_payload_segments(segments):
        frames, _ = application_frames(segment["payload"])
        for frame in frames:
            if frame["opcode"] == 0x65 and frame["login_envelope_bytes"] == 128:
                prefix = frame["bytes"][5 : 5 + LOGIN_ENVELOPE_BYTES]
                if prefix not in prefixes:
                    prefixes.append(prefix)

    result = []
    for prefix_index, prefix in enumerate(prefixes):
        result.append((f"login-prefix-{prefix_index}", prefix))
        for length in (16, 24, 32):
            for offset in range(0, len(prefix) - length + 1, 4):
                result.append(
                    (f"login-prefix-{prefix_index}/offset-{offset}/length-{length}", prefix[offset : offset + length])
                )
        low_words_le = b"".join(prefix[offset : offset + 4] for offset in range(0, 128, 8))
        low_words_be = b"".join(
            prefix[offset : offset + 4][::-1] for offset in range(0, 128, 8)
        )
        for label, words in (("low32-le", low_words_le), ("low32-be", low_words_be)):
            result.append((f"login-prefix-{prefix_index}/{label}", words))
            for length in (16, 24, 32):
                for offset in range(0, len(words) - length + 1, 4):
                    result.append(
                        (f"login-prefix-{prefix_index}/{label}/offset-{offset}/length-{length}", words[offset : offset + length])
                    )
        for slot_count in (15, 16):
            for column in range(8):
                value = bytes(
                    prefix[slot * 8 + column] for slot in range(slot_count)
                )
                result.append(
                    (
                        f"login-prefix-{prefix_index}/slots-{slot_count}/column-{column}",
                        value,
                    )
                )
                result.append(
                    (
                        f"login-prefix-{prefix_index}/slots-{slot_count}/column-{column}-reverse",
                        value[::-1],
                    )
                )
    return result


def load_candidates(args):
    candidates = []
    wanted = {key.casefold() for key in args.ini_key}
    assignment = re.compile(r"^\s*([^#;][^=]*?)\s*=\s*(.*?)\s*$")
    for path in args.ini:
        text = read_text(path.resolve())
        found = set()
        for line in text.splitlines():
            match = assignment.match(line)
            if not match:
                continue
            key, value = match.groups()
            if value and (args.all_ini_values or key.casefold() in wanted):
                candidates.append((f"ini:{path.name}:{key}", value.encode("utf-8")))
                found.add(key.casefold())
        missing = set() if args.all_ini_values else wanted - found
        if missing:
            names = ", ".join(sorted(missing))
            raise AnalysisError(f"INI keys not found in {path}: {names}")

    for path in args.candidate_file:
        for line_number, value in enumerate(read_text(path.resolve()).splitlines(), 1):
            if value:
                candidates.append((f"file:{path.name}:line-{line_number}", value.encode("utf-8")))
    if args.login_prefix_candidates:
        candidates.extend(login_prefix_candidates(args))
    if not candidates:
        raise AnalysisError("No candidates were loaded")
    return candidates


def decoded_forms(value):
    forms = [("utf8", value)]
    try:
        text = value.decode("utf-8")
        forms.append(("utf16le", text.encode("utf-16le")))
    except UnicodeDecodeError:
        pass
    try:
        decoded = base64.b64decode(value, validate=True)
        if decoded:
            forms.append(("base64", decoded))
    except (binascii.Error, ValueError):
        pass
    try:
        decoded = bytes.fromhex(value.decode("ascii"))
        if decoded:
            forms.append(("hex", decoded))
    except (UnicodeDecodeError, ValueError):
        pass
    return forms


def derived_keys(source_label, value):
    seen = set()
    for form_label, raw in decoded_forms(value):
        variants = [
            ("md5", hashlib.md5(raw).digest()),
            ("sha1-prefix16", hashlib.sha1(raw).digest()[:16]),
            ("sha256", hashlib.sha256(raw).digest()),
        ]
        if len(raw) in (16, 24, 32):
            variants.append(("raw", raw))
        for length in (16, 24, 32):
            if len(raw) < length:
                variants.append((f"zero-pad{length}", raw.ljust(length, b"\0")))
                repeats = (length + len(raw) - 1) // len(raw) if raw else 0
                if repeats:
                    variants.append((f"repeat{length}", (raw * repeats)[:length]))
            elif len(raw) > length:
                variants.append((f"prefix{length}", raw[:length]))
        for derivation, key in variants:
            fingerprint = hashlib.sha256(key).digest()
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            yield f"{source_label}/{form_label}/{derivation}", key


def encrypted_frames(args):
    capture = args.capture.resolve()
    if not capture.is_file() or capture.suffix.casefold() != ".pcapng":
        raise AnalysisError(f"Capture is not an external pcapng file: {capture}")
    _, segments = read_segments(
        capture,
        args.port,
        args.local_address,
        args.remote_address,
    )
    selected = []
    for segment in unique_payload_segments(segments):
        frames, _ = application_frames(segment["payload"])
        for frame in frames:
            if frame["plaintext_length"] is None:
                continue
            if (
                args.plaintext_remainder
                and frame["plaintext_remainder"] not in args.plaintext_remainder
            ):
                continue
            ciphertext = frame["bytes"][frame["ciphertext_offset"] :]
            if ciphertext and len(ciphertext) % 16 == 0:
                selected.append((ciphertext, frame["plaintext_length"]))
    if not selected:
        raise AnalysisError("No block-aligned application frames matched")
    return selected


def expected_needles(args):
    needles = []
    for value in args.expected_text:
        needles.extend((value.encode("utf-8"), value.encode("utf-16le")))
    for value in args.expected_integer:
        if value < 0:
            raise AnalysisError("Expected integers must be non-negative")
        ascii_value = str(value).encode("ascii")
        needles.extend((ascii_value, ascii_value.decode().encode("utf-16le")))
        if value <= 0xFFFFFFFF:
            needles.extend((struct.pack("<I", value), struct.pack(">I", value)))
        if value <= 0xFFFFFFFFFFFFFFFF:
            needles.extend((struct.pack("<Q", value), struct.pack(">Q", value)))
    return list(dict.fromkeys(needle for needle in needles if needle))


def printable_ratio(value):
    if not value:
        return 0.0
    printable = sum(byte in (9, 10, 13) or 32 <= byte <= 126 for byte in value)
    return printable / len(value)


def cipher_algorithms(args, key):
    selected = args.cipher or ("AES", "SM4")
    if "AES" in selected and len(key) in (16, 24, 32):
        yield f"AES-{len(key) * 8}", algorithms.AES(key)
    if "SM4" in selected and len(key) == 16:
        yield "SM4", algorithms.SM4(key)


def score_candidate(label, cipher_label, algorithm, frames, needles):
    plaintexts = []
    zero_tails = 0
    frames_with_padding = 0
    for ciphertext, plaintext_length in frames:
        decryptor = Cipher(algorithm, modes.ECB()).decryptor()
        decrypted = decryptor.update(ciphertext) + decryptor.finalize()
        plaintexts.append(decrypted[:plaintext_length])
        padding = decrypted[plaintext_length:]
        if padding:
            frames_with_padding += 1
            zero_tails += not any(padding)
    expected_hits = sum(plain.count(needle) for plain in plaintexts for needle in needles)
    utf8_frames = sum(1 for plain in plaintexts if try_decode(plain))
    average_printable = sum(printable_ratio(plain) for plain in plaintexts) / len(plaintexts)
    score = expected_hits * 100 + zero_tails * 20 + utf8_frames * 5 + average_printable * 10
    return {
        "candidate": f"{label}/{cipher_label}",
        "score": round(score, 3),
        "expected_hits": expected_hits,
        "frames_with_padding": frames_with_padding,
        "zero_tail_frames": zero_tails,
        "utf8_frames": utf8_frames,
        "average_printable": round(average_printable, 4),
    }


def try_decode(value):
    try:
        value.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def main():
    args = parse_args()
    try:
        candidates = load_candidates(args)
        frames = encrypted_frames(args)
        needles = expected_needles(args)
        results = [
            score_candidate(label, cipher_label, algorithm, frames, needles)
            for source_label, value in candidates
            for label, key in derived_keys(source_label, value)
            for cipher_label, algorithm in cipher_algorithms(args, key)
        ]
    except (AnalysisError, OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
    results.sort(
        key=lambda item: (
            item["score"],
            item["expected_hits"],
            item["zero_tail_frames"],
        ),
        reverse=True,
    )
    summary = {
        "capture": str(args.capture.resolve()),
        "frames": len(frames),
        "sources": len(candidates),
        "derived_candidates": len(results),
        "results": results[: args.top],
    }
    print("EIM_TCP_CRYPTO " + json.dumps(summary, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
