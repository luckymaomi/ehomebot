from __future__ import annotations

import sqlite3
import struct
from pathlib import Path


class SnapshotError(RuntimeError):
    pass


def _state(path: Path) -> tuple[bool, int, int]:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return False, 0, 0
    return True, stat.st_size, stat.st_mtime_ns


def _decode_database(raw: bytes) -> tuple[bytearray, bytes]:
    header = b"SQLite format 3\x00"
    if len(raw) < 16:
        raise SnapshotError("数据库文件不完整")
    key = bytes(value ^ expected for value, expected in zip(raw[:16], header))
    decoded = bytearray(bytes(value ^ key[index % len(key)] for index, value in enumerate(raw)))
    if decoded[:16] != header:
        raise SnapshotError("无法识别加密 SQLite 数据库")
    return decoded, key


def _merge_wal(snapshot: bytearray, raw_wal: bytes, key: bytes) -> None:
    if not raw_wal:
        return
    if len(raw_wal) < 32:
        raise SnapshotError("WAL 文件不完整")
    magic, _version, page_size = struct.unpack_from(">III", raw_wal, 0)
    if magic not in {0x377F0682, 0x377F0683}:
        raise SnapshotError("WAL 文件格式无效")
    if page_size == 1:
        page_size = 65536
    if page_size < 512 or page_size > 65536 or page_size & (page_size - 1):
        raise SnapshotError("WAL 页大小无效")
    salt1, salt2 = struct.unpack_from(">II", raw_wal, 16)
    frame_size = page_size + 24
    frames: list[tuple[int, int, bytes]] = []
    offset = 32
    while offset + frame_size <= len(raw_wal):
        page, database_pages, frame_salt1, frame_salt2 = struct.unpack_from(">IIII", raw_wal, offset)
        if frame_salt1 != salt1 or frame_salt2 != salt2 or page == 0:
            break
        start = offset + 24
        payload = bytes(value ^ key[index % len(key)] for index, value in enumerate(raw_wal[start:start + page_size]))
        frames.append((page, database_pages, payload))
        offset += frame_size
    commits = [index for index, (_page, pages, _payload) in enumerate(frames) if pages]
    if not commits:
        return
    last = commits[-1]
    database_pages = frames[last][1]
    final_size = page_size * database_pages
    if len(snapshot) < final_size:
        snapshot.extend(bytes(final_size - len(snapshot)))
    for page, _pages, payload in frames[:last + 1]:
        start = (page - 1) * page_size
        if start + page_size > len(snapshot):
            snapshot.extend(bytes(start + page_size - len(snapshot)))
        snapshot[start:start + page_size] = payload
    del snapshot[final_size:]


def connect_snapshot(database_path: Path, attempts: int = 5):
    database_path = Path(database_path)
    wal_path = Path(str(database_path) + "-wal")
    for _ in range(attempts):
        before = (_state(database_path), _state(wal_path))
        raw_database = database_path.read_bytes()
        try:
            raw_wal = wal_path.read_bytes()
        except FileNotFoundError:
            raw_wal = b""
        after = (_state(database_path), _state(wal_path))
        if before != after:
            continue
        snapshot, key = _decode_database(raw_database)
        _merge_wal(snapshot, raw_wal, key)
        if len(snapshot) < 20:
            raise SnapshotError("SQLite 快照不完整")
        snapshot[18] = 1
        snapshot[19] = 1
        connection = sqlite3.connect(":memory:")
        connection.deserialize(bytes(snapshot))
        connection.row_factory = sqlite3.Row
        if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            connection.close()
            raise SnapshotError("SQLite quick_check 未通过")
        connection.execute("PRAGMA query_only = ON")
        return connection
    raise SnapshotError("数据库在连续快照期间发生变化")


def discover_account_root(eim_root: Path | None = None) -> Path:
    root = Path(eim_root) if eim_root else Path.home() / "AppData" / "Local" / "Csair" / "eIM"
    if not root.is_dir():
        raise SnapshotError(f"找不到 E 家账号目录：{root}")
    candidates = []
    for child in root.iterdir():
        message = child / "db" / "msg.db"
        contact = child / "db" / "contact.db"
        if message.is_file() and contact.is_file():
            candidates.append((_state(message)[2], child))
    if not candidates:
        raise SnapshotError(f"找不到可用账号数据库：{root}")
    return max(candidates)[1]
