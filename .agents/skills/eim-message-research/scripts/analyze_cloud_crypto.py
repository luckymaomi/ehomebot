"""mitmdump addon for offline eIM history envelope and crypto experiments.

The addon reads the public HTTP key from the installed client and prints only
derived diagnostics. It never writes capture content or key material.
"""

import base64
import hashlib
import json
import urllib.parse
from collections import Counter
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.serialization import load_pem_public_key


TARGET = "/remote-message-client/message/"
DEFAULT_CONFIG = Path(r"D:\ehome\app\config\config.ini")


def load_http_public_key():
    config = DEFAULT_CONFIG.read_text(encoding="utf-8")
    for line in config.splitlines():
        if line.startswith("RSA_PUBLIC_KEY"):
            pem = bytes.fromhex(line.split("=", 1)[1].strip())
            return pem, load_pem_public_key(pem)
    raise RuntimeError("RSA_PUBLIC_KEY not found")


HTTP_PUBLIC_KEY_PEM, HTTP_PUBLIC_KEY = load_http_public_key()


def load(loader):
    numbers = HTTP_PUBLIC_KEY.public_numbers()
    print(
        "EIM_PUBLIC_KEY "
        + json.dumps(
            {
                "key_size": HTTP_PUBLIC_KEY.key_size,
                "exponent": numbers.e,
                "pem_sha256": hashlib.sha256(HTTP_PUBLIC_KEY_PEM).hexdigest(),
            },
            separators=(",", ":"),
        )
    )


def decode_form(body):
    values = urllib.parse.parse_qs(body, keep_blank_values=True)
    return {key: items[-1] for key, items in values.items()}


def decode_base64(value):
    try:
        return base64.b64decode(value, validate=True)
    except Exception:
        return b""


def key_candidates(form, flow):
    signature = form.get("signature", "")
    try:
        signature_hex = bytes.fromhex(signature)
    except ValueError:
        signature_hex = b""
    sources = {
        "data": decode_base64(form.get("data", "")),
        "sign": decode_base64(form.get("sign", "")),
        "signature.hex": signature_hex,
        "signature.ascii": signature.encode(),
        "jsonData": form.get("jsonData", "").encode(),
        "request-id": flow.response.headers.get("Request-Id", "").encode(),
        "x-br-response": flow.response.headers.get("x-br-response", "").encode(),
    }
    seen = set()
    result = []
    for name, value in sources.items():
        if not value:
            continue
        variants = {"md5": hashlib.md5(value).digest(), "sha256": hashlib.sha256(value).digest()}
        for size in (16, 24, 32):
            if len(value) >= size:
                variants[f"first{size}"] = value[:size]
                variants[f"last{size}"] = value[-size:]
        for variant, candidate in variants.items():
            if len(candidate) not in (16, 24, 32) or candidate in seen:
                continue
            seen.add(candidate)
            result.append((f"{name}.{variant}", candidate))
    return result


def validated_plaintext(value):
    if not value:
        return None
    padding = value[-1]
    if padding < 1 or padding > 16 or value[-padding:] != bytes([padding]) * padding:
        return None
    plain = value[:-padding]
    try:
        decoded = plain.decode("utf-8")
        json.loads(decoded)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return plain


def decrypt_candidates(ciphertext, form, flow):
    if not ciphertext or len(ciphertext) % 16:
        return []
    ivs = [("zero", bytes(16))]
    signature = form.get("signature", "")
    try:
        signature_bytes = bytes.fromhex(signature)
    except ValueError:
        signature_bytes = b""
    if len(signature_bytes) >= 16:
        ivs.extend(
            [
                ("signature.first16", signature_bytes[:16]),
                ("signature.last16", signature_bytes[-16:]),
            ]
        )

    scored = []
    for key_name, key in key_candidates(form, flow):
        algorithm_specs = [("AES", algorithms.AES(key))]
        if len(key) == 16 and hasattr(algorithms, "SM4"):
            algorithm_specs.append(("SM4", algorithms.SM4(key)))
        for algorithm_name, algorithm in algorithm_specs:
            mode_specs = [("ECB", modes.ECB())]
            mode_specs.extend((f"CBC.{iv_name}", modes.CBC(iv)) for iv_name, iv in ivs)
            for mode_name, mode in mode_specs:
                try:
                    decryptor = Cipher(algorithm, mode).decryptor()
                    plain = decryptor.update(ciphertext) + decryptor.finalize()
                except Exception:
                    continue
                validated = validated_plaintext(plain)
                if validated is not None:
                    scored.append((algorithm_name, mode_name, key_name, validated[:48]))
    return scored


def signature_candidates(form):
    expected = form.get("signature", "").lower()
    sources = {
        "jsonData.text": form.get("jsonData", "").encode(),
        "data.text": form.get("data", "").encode(),
        "data.bytes": decode_base64(form.get("data", "")),
        "sign.text": form.get("sign", "").encode(),
        "sign.bytes": decode_base64(form.get("sign", "")),
    }
    sources.update(
        {
            "data+jsonData": sources["data.text"] + sources["jsonData.text"],
            "jsonData+data": sources["jsonData.text"] + sources["data.text"],
            "data+sign+jsonData": sources["data.text"] + sources["sign.text"] + sources["jsonData.text"],
        }
    )
    matches = []
    for name, value in sources.items():
        if not value:
            continue
        for algorithm_name in ("sha256", "sm3"):
            if algorithm_name in hashlib.algorithms_available:
                digest = hashlib.new(algorithm_name, value).hexdigest().lower()
                if digest == expected:
                    matches.append(f"{algorithm_name}({name})")
    return matches


def response(flow):
    if TARGET not in flow.request.path or flow.response is None:
        return
    form = decode_form(flow.request.get_text(strict=False) or "")
    try:
        envelope = json.loads(flow.response.get_text(strict=False) or "{}")
    except json.JSONDecodeError:
        envelope = {}
    ciphertext = decode_base64(envelope.get("objRes", ""))
    blocks = [ciphertext[index : index + 16] for index in range(0, len(ciphertext), 16)]
    counts = Counter(blocks)
    summary = {
        "path": flow.request.path,
        "form_lengths": {key: len(value) for key, value in form.items()},
        "decoded_lengths": {
            "data": len(decode_base64(form.get("data", ""))),
            "sign": len(decode_base64(form.get("sign", ""))),
        },
        "signature_matches": signature_candidates(form),
        "http_status": flow.response.status_code,
        "intRes": envelope.get("intRes"),
        "cipher_bytes": len(ciphertext),
        "block_aligned": len(ciphertext) % 16 == 0,
        "blocks": len(blocks),
        "duplicate_block_kinds": sum(1 for count in counts.values() if count > 1),
        "max_block_repeat": max(counts.values(), default=0),
    }
    print("EIM_CRYPTO_SUMMARY " + json.dumps(summary, ensure_ascii=False, separators=(",", ":")))
    best = [
        {
            "algorithm": algorithm,
            "mode": mode,
            "key": key,
            "head_hex": head.hex(),
        }
        for algorithm, mode, key, head in decrypt_candidates(ciphertext, form, flow)
    ]
    print("EIM_CRYPTO_CANDIDATES " + json.dumps({"path": flow.request.path, "best": best}, separators=(",", ":")))
