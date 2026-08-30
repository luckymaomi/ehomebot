"""Reusable primitives for the confirmed eIM TCP envelope and cipher."""

import re
import secrets
import struct
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


AES_BLOCK_BYTES = 16
COMMAND_HEAD_BYTES = 8
LOGIN_ENVELOPE_BYTES = 128
LOGIN_SESSION_KEY_BYTES = 16
LOGIN_KEY_HALF_DIGITS = 10


class ImProtocolError(RuntimeError):
    pass


def configured_im_public_key(path):
    config = Path(path).resolve()
    raw = config.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            pass
    else:
        raise ImProtocolError(f"Cannot decode eIM config: {config}")

    match = re.search(r"^\s*IM_RSA_PUBLIC_KEY\s*=\s*(\d+)\s*$", text, re.MULTILINE)
    if not match:
        raise ImProtocolError("IM_RSA_PUBLIC_KEY was not found")
    value = match.group(1)
    if len(value) != LOGIN_KEY_HALF_DIGITS * 2:
        raise ImProtocolError("IM_RSA_PUBLIC_KEY does not use two 10-digit fields")
    modulus = int(value[:LOGIN_KEY_HALF_DIGITS])
    exponent = int(value[LOGIN_KEY_HALF_DIGITS:])
    if modulus <= 255 or exponent <= 1:
        raise ImProtocolError("IM_RSA_PUBLIC_KEY contains invalid parameters")
    return modulus, exponent


def encrypt_login_envelope(session_key, modulus, exponent):
    if len(session_key) != LOGIN_SESSION_KEY_BYTES:
        raise ImProtocolError("The IM session key must contain exactly 16 bytes")
    return b"".join(
        struct.pack("<Q", pow(value, exponent, modulus)) for value in session_key
    )


def decrypt_login_envelope(envelope, modulus, exponent):
    if len(envelope) != LOGIN_ENVELOPE_BYTES:
        raise ImProtocolError("The login envelope must contain exactly 128 bytes")
    reverse = {}
    for value in range(256):
        encrypted = pow(value, exponent, modulus)
        if encrypted in reverse:
            raise ImProtocolError("The configured public key is not unique over bytes")
        reverse[encrypted] = value
    result = []
    for offset in range(0, len(envelope), 8):
        encrypted = struct.unpack_from("<Q", envelope, offset)[0]
        if encrypted not in reverse:
            raise ImProtocolError("A login-envelope slot is outside the byte dictionary")
        result.append(reverse[encrypted])
    return bytes(result)


def decrypt_login_command(frame, modulus, exponent):
    if frame.get("opcode") != 0x65:
        raise ImProtocolError("The selected frame is not a login frame")
    if frame.get("login_envelope_bytes") != LOGIN_ENVELOPE_BYTES:
        raise ImProtocolError("The login frame does not use the confirmed envelope length")
    raw = frame["bytes"]
    envelope = raw[5 : 5 + LOGIN_ENVELOPE_BYTES]
    session_key = decrypt_login_envelope(envelope, modulus, exponent)
    ciphertext = raw[frame["ciphertext_offset"] :]
    plaintext = decrypt_blocks(ciphertext, frame["plaintext_length"], session_key)
    return session_key, plaintext, parse_command_head(plaintext)


def select_login_command(frames, wanted_command, modulus, exponent):
    matches = []
    for frame in frames:
        try:
            session_key, plaintext, command = decrypt_login_command(
                frame, modulus, exponent
            )
        except (ImProtocolError, KeyError, TypeError):
            continue
        if command["command"] == wanted_command:
            matches.append((frame, session_key, plaintext, command))
    if not matches:
        raise ImProtocolError(
            f"Login command 0x{wanted_command:04x} was not found in the capture"
        )
    first = matches[0]
    if any(item[1:] != first[1:] for item in matches[1:]):
        raise ImProtocolError(
            f"Multiple different login commands 0x{wanted_command:04x} were found"
        )
    return first


def generate_session_key():
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    return "".join(secrets.choice(alphabet) for _ in range(16)).encode("ascii")


def encrypt_blocks(plaintext, session_key):
    if len(session_key) != LOGIN_SESSION_KEY_BYTES:
        raise ImProtocolError("AES-128 requires a 16-byte session key")
    padding = (-len(plaintext)) % AES_BLOCK_BYTES
    padded = plaintext + b"\0" * padding
    encryptor = Cipher(algorithms.AES(session_key), modes.ECB()).encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def decrypt_blocks(ciphertext, plaintext_length, session_key):
    if not ciphertext or len(ciphertext) % AES_BLOCK_BYTES:
        raise ImProtocolError("Ciphertext is not a non-empty sequence of AES blocks")
    if plaintext_length < 0 or plaintext_length > len(ciphertext):
        raise ImProtocolError("Plaintext length exceeds the encrypted body")
    decryptor = Cipher(algorithms.AES(session_key), modes.ECB()).decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    if any(padded[plaintext_length:]):
        raise ImProtocolError("Encrypted body does not have the expected zero padding")
    return padded[:plaintext_length]


def build_login_frame(plaintext, session_key, modulus, exponent):
    envelope = encrypt_login_envelope(session_key, modulus, exponent)
    ciphertext = encrypt_blocks(plaintext, session_key)
    remainder = len(plaintext) % AES_BLOCK_BYTES
    total_length = 5 + len(envelope) + 1 + len(ciphertext)
    return (
        b"\x65"
        + struct.pack(">I", total_length)
        + envelope
        + bytes([remainder])
        + ciphertext
    )


def build_data_frame(plaintext, session_key, opcode=0x67):
    if opcode not in (0x64, 0x66, 0x67):
        raise ImProtocolError(f"Unsupported data-frame opcode: 0x{opcode:02x}")
    ciphertext = encrypt_blocks(plaintext, session_key)
    remainder = len(plaintext) % AES_BLOCK_BYTES
    total_length = 6 + len(ciphertext)
    return bytes([opcode]) + struct.pack(">I", total_length) + bytes([remainder]) + ciphertext


def parse_command_head(plaintext):
    if len(plaintext) < COMMAND_HEAD_BYTES:
        raise ImProtocolError("Command plaintext is shorter than its 8-byte head")
    declared_length, command, sequence = struct.unpack_from(">HHI", plaintext)
    if declared_length != len(plaintext):
        raise ImProtocolError(
            f"Command length mismatch: {declared_length} versus {len(plaintext)}"
        )
    return {
        "length": declared_length,
        "command": command,
        "sequence": sequence,
        "payload": plaintext[COMMAND_HEAD_BYTES:],
    }


def build_command(command, sequence, payload):
    total_length = COMMAND_HEAD_BYTES + len(payload)
    if total_length > 0xFFFF:
        raise ImProtocolError("Command plaintext exceeds its 16-bit length field")
    return struct.pack(">HHI", total_length, command, sequence) + payload
