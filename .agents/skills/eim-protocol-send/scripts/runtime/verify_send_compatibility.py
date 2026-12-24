"""用已保存的客户端身份样本验证新版本的一条原生文本发送。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / "src" / "channels").is_dir())
RESEARCH_OUTPUT = (ROOT / "research-output").resolve()
sys.path.insert(0, str(ROOT / "src"))

from channels.outbound.native import protocol as research_protocol  # noqa: E402


def _evidence_path(value: str) -> Path:
    path = Path(value).resolve()
    if RESEARCH_OUTPUT not in path.parents or not path.is_file():
        raise argparse.ArgumentTypeError("证据文件必须位于 research-output 且已经存在")
    return path


def _load_identity(path: Path) -> tuple[str, str]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        version = str(payload["file_version"])
        digest = str(payload["sha256"])
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise SystemExit(f"兼容性证据无效：{path}") from exc
    if not version or len(digest) != 64 or any(char not in "0123456789abcdefABCDEF" for char in digest):
        raise SystemExit(f"兼容性证据缺少有效版本或 SHA-256：{path}")
    return version, digest.lower()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--evidence", type=_evidence_path)
    args, remaining = parser.parse_known_args(argv)
    if args.self_check:
        assert hasattr(research_protocol, "_runtime_identity")
        assert "dispatchCall(frame.dispatcherThis, 61" in research_protocol.SCRIPT.read_text(encoding="utf-8")
        current_script = Path(__file__).with_name("verify_8_17_010_send.py")
        assert current_script.is_file()
        assert "0x359970" in Path(__file__).with_name("probe_8_17_010_command61.js").read_text(encoding="utf-8")
        print("SELF_CHECK_PASS: evidence-routed version adapters and command=61 ACK verifiers.")
        return 0
    if args.evidence is None:
        parser.error("必须提供 --evidence")
    version, digest = _load_identity(args.evidence)
    if version == "8.17.010":
        if any(item == "--content-file" or item.startswith("--content-file=") for item in remaining):
            raise SystemExit("8.17.010 适配器只发送固定验证文本，请移除 --content-file")
        from verify_8_17_010_send import main as verify_current_client  # noqa: PLC0415

        return int(verify_current_client(["--evidence", str(args.evidence), *remaining]))
    if version != "8.16.020":
        raise SystemExit(f"尚无 {version} 的独立取证发送适配器")
    research_protocol.EXPECTED_VERSION = version
    research_protocol.EXPECTED_EIM_SHA256 = digest
    sys.argv = [sys.argv[0], *remaining]
    return int(research_protocol.main())


if __name__ == "__main__":
    raise SystemExit(main())
