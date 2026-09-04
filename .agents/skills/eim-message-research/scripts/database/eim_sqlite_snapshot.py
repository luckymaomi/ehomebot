"""Build a transaction-consistent in-memory snapshot of an eIM SQLite database."""

import sqlite3
import struct
from dataclasses import dataclass
from pathlib import Path


SQLITE_HEADER = b"SQLite format 3\x00"
WAL_HEADER_BYTES = 32
WAL_FRAME_HEADER_BYTES = 24
WAL_MAGICS = {0x377F0682, 0x377F0683}


class SnapshotError(RuntimeError):
    pass


@dataclass(frozen=True)
class FileState:
    exists: bool
    size: int
    modified_ns: int


def file_state(path):
    try:
        stat = path.stat()
    except FileNotFoundError:
        return FileState(False, 0, 0)
    return FileState(True, stat.st_size, stat.st_mtime_ns)


def source_state(database_path):
    return tuple(file_state(Path(str(database_path) + suffix)) for suffix in ("", "-wal", "-shm"))


def xor_bytes(data, key):
    return bytes(value ^ key[index % len(key)] for index, value in enumerate(data))


def decode_main_database(raw):
    if len(raw) < len(SQLITE_HEADER):
        raise SnapshotError("Database is shorter than the SQLite header")
    key = bytes(value ^ expected for value, expected in zip(raw[:16], SQLITE_HEADER))
    decoded = bytearray(xor_bytes(raw, key))
    if decoded[:16] != SQLITE_HEADER:
        raise SnapshotError("Decoded database header is not SQLite")
    return decoded, key


def committed_wal_frames(raw_wal, key):
    if not raw_wal:
        return None
    if len(raw_wal) < WAL_HEADER_BYTES:
        raise SnapshotError("WAL is shorter than its header")

    magic, _version, page_size = struct.unpack_from(">III", raw_wal, 0)
    if magic not in WAL_MAGICS:
        raise SnapshotError(f"Unexpected WAL magic: 0x{magic:08x}")
    if page_size == 1:
        page_size = 65536
    if page_size < 512 or page_size > 65536 or page_size & (page_size - 1):
        raise SnapshotError(f"Invalid WAL page size: {page_size}")

    salt1, salt2 = struct.unpack_from(">II", raw_wal, 16)
    frame_bytes = WAL_FRAME_HEADER_BYTES + page_size
    frames = []
    offset = WAL_HEADER_BYTES
    while offset + frame_bytes <= len(raw_wal):
        page_number, database_pages, frame_salt1, frame_salt2 = struct.unpack_from(">IIII", raw_wal, offset)
        if frame_salt1 != salt1 or frame_salt2 != salt2:
            break
        if page_number == 0:
            raise SnapshotError("WAL frame has page number zero")
        payload_start = offset + WAL_FRAME_HEADER_BYTES
        payload = xor_bytes(raw_wal[payload_start : payload_start + page_size], key)
        frames.append((page_number, database_pages, payload))
        offset += frame_bytes

    last_commit = None
    for index, (_page_number, database_pages, _payload) in enumerate(frames):
        if database_pages:
            last_commit = index
    if last_commit is None:
        return None
    return page_size, frames[: last_commit + 1], frames[last_commit][1]


def merge_snapshot(raw_database, raw_wal):
    snapshot, key = decode_main_database(raw_database)
    committed = committed_wal_frames(raw_wal, key)
    if committed is not None:
        page_size, frames, database_pages = committed
        final_size = page_size * database_pages
        if len(snapshot) < final_size:
            snapshot.extend(bytes(final_size - len(snapshot)))
        for page_number, _database_pages, payload in frames:
            start = (page_number - 1) * page_size
            stop = start + page_size
            if stop > len(snapshot):
                snapshot.extend(bytes(stop - len(snapshot)))
            snapshot[start:stop] = payload
        del snapshot[final_size:]

    if len(snapshot) < 20:
        raise SnapshotError("Merged snapshot has an incomplete SQLite header")
    snapshot[18] = 1
    snapshot[19] = 1
    return bytes(snapshot)


def read_consistent_snapshot(database_path, attempts=5):
    database_path = Path(database_path)
    wal_path = Path(str(database_path) + "-wal")
    for _attempt in range(attempts):
        before = source_state(database_path)
        raw_database = database_path.read_bytes()
        try:
            raw_wal = wal_path.read_bytes()
        except FileNotFoundError:
            raw_wal = b""
        after = source_state(database_path)
        if before == after:
            return merge_snapshot(raw_database, raw_wal)
    raise SnapshotError(f"Database changed during {attempts} consecutive snapshot attempts")


def connect_snapshot(database_path, attempts=5):
    snapshot = read_consistent_snapshot(database_path, attempts=attempts)
    connection = sqlite3.connect(":memory:")
    connection.deserialize(snapshot)
    connection.row_factory = sqlite3.Row
    quick_check = connection.execute("PRAGMA quick_check").fetchone()[0]
    if quick_check != "ok":
        connection.close()
        raise SnapshotError(f"SQLite quick_check failed: {quick_check}")
    connection.execute("PRAGMA query_only = ON")
    return connection


def discover_account_root(eim_root=None):
    root = Path(eim_root) if eim_root else Path.home() / "AppData" / "Local" / "Csair" / "eIM"
    candidates = []
    for child in root.iterdir():
        message_database = child / "db" / "msg.db"
        contact_database = child / "db" / "contact.db"
        if message_database.is_file() and contact_database.is_file():
            wal = Path(str(message_database) + "-wal")
            newest = max(message_database.stat().st_mtime_ns, file_state(wal).modified_ns)
            candidates.append((newest, child))
    if not candidates:
        raise SnapshotError(f"No account database found below {root}")
    candidates.sort(reverse=True)
    return candidates[0][1]
