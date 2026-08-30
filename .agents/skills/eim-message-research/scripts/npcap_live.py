"""Minimal ctypes wrapper for live packet capture through an installed Npcap."""

import ctypes
import os
from pathlib import Path


PCAP_ERRBUF_SIZE = 256


class NpcapError(RuntimeError):
    pass


class PcapAddress(ctypes.Structure):
    pass


class PcapInterface(ctypes.Structure):
    pass


PcapAddress._fields_ = [
    ("next", ctypes.POINTER(PcapAddress)),
    ("addr", ctypes.c_void_p),
    ("netmask", ctypes.c_void_p),
    ("broadaddr", ctypes.c_void_p),
    ("dstaddr", ctypes.c_void_p),
]
PcapInterface._fields_ = [
    ("next", ctypes.POINTER(PcapInterface)),
    ("name", ctypes.c_char_p),
    ("description", ctypes.c_char_p),
    ("addresses", ctypes.POINTER(PcapAddress)),
    ("flags", ctypes.c_uint),
]


class Timeval(ctypes.Structure):
    _fields_ = [("seconds", ctypes.c_long), ("microseconds", ctypes.c_long)]


class PcapPacketHeader(ctypes.Structure):
    _fields_ = [
        ("timestamp", Timeval),
        ("captured_length", ctypes.c_uint),
        ("original_length", ctypes.c_uint),
    ]


class BpfProgram(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint), ("instructions", ctypes.c_void_p)]


def _decode(value):
    if not value:
        return ""
    for encoding in ("utf-8", "mbcs"):
        try:
            return value.decode(encoding)
        except UnicodeDecodeError:
            pass
    return value.decode("latin-1", errors="replace")


class Npcap:
    def __init__(self, directory=Path(r"C:\Windows\System32\Npcap")):
        self.directory = Path(directory).resolve()
        library = self.directory / "wpcap.dll"
        if not library.is_file():
            raise NpcapError(f"Npcap library was not found: {library}")
        self._dll_directory = os.add_dll_directory(str(self.directory))
        self.library = ctypes.WinDLL(str(library))
        self._declare_functions()

    def _declare_functions(self):
        lib = self.library
        lib.pcap_findalldevs.argtypes = [
            ctypes.POINTER(ctypes.POINTER(PcapInterface)),
            ctypes.c_char_p,
        ]
        lib.pcap_findalldevs.restype = ctypes.c_int
        lib.pcap_freealldevs.argtypes = [ctypes.POINTER(PcapInterface)]
        lib.pcap_open_live.argtypes = [
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_char_p,
        ]
        lib.pcap_open_live.restype = ctypes.c_void_p
        lib.pcap_close.argtypes = [ctypes.c_void_p]
        lib.pcap_compile.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(BpfProgram),
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        lib.pcap_compile.restype = ctypes.c_int
        lib.pcap_setfilter.argtypes = [ctypes.c_void_p, ctypes.POINTER(BpfProgram)]
        lib.pcap_setfilter.restype = ctypes.c_int
        lib.pcap_freecode.argtypes = [ctypes.POINTER(BpfProgram)]
        lib.pcap_datalink.argtypes = [ctypes.c_void_p]
        lib.pcap_datalink.restype = ctypes.c_int
        lib.pcap_next_ex.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.POINTER(PcapPacketHeader)),
            ctypes.POINTER(ctypes.POINTER(ctypes.c_ubyte)),
        ]
        lib.pcap_next_ex.restype = ctypes.c_int
        lib.pcap_geterr.argtypes = [ctypes.c_void_p]
        lib.pcap_geterr.restype = ctypes.c_char_p

    def devices(self):
        errbuf = ctypes.create_string_buffer(PCAP_ERRBUF_SIZE)
        head = ctypes.POINTER(PcapInterface)()
        if self.library.pcap_findalldevs(ctypes.byref(head), errbuf) != 0:
            raise NpcapError(_decode(errbuf.value) or "pcap_findalldevs failed")
        result = []
        try:
            current = head
            while current:
                item = current.contents
                result.append(
                    {
                        "name": _decode(item.name),
                        "description": _decode(item.description),
                        "flags": item.flags,
                    }
                )
                current = item.next
        finally:
            if head:
                self.library.pcap_freealldevs(head)
        return result

    def open(self, device, capture_filter, timeout_ms=200):
        return LiveCapture(self, device, capture_filter, timeout_ms)


class LiveCapture:
    def __init__(self, npcap, device, capture_filter, timeout_ms):
        self.npcap = npcap
        self.device = device
        self.handle = None
        errbuf = ctypes.create_string_buffer(PCAP_ERRBUF_SIZE)
        handle = npcap.library.pcap_open_live(
            device.encode("ascii"),
            65535,
            1,
            timeout_ms,
            errbuf,
        )
        if not handle:
            raise NpcapError(_decode(errbuf.value) or f"Cannot open Npcap device: {device}")
        self.handle = handle
        program = BpfProgram()
        try:
            if npcap.library.pcap_compile(
                handle,
                ctypes.byref(program),
                capture_filter.encode("ascii"),
                1,
                0xFFFFFFFF,
            ) != 0:
                raise NpcapError(self._error("Npcap filter compilation failed"))
            if npcap.library.pcap_setfilter(handle, ctypes.byref(program)) != 0:
                raise NpcapError(self._error("Npcap filter installation failed"))
        finally:
            npcap.library.pcap_freecode(ctypes.byref(program))
        self.link_type = npcap.library.pcap_datalink(handle)

    def _error(self, fallback):
        value = self.npcap.library.pcap_geterr(self.handle)
        return _decode(value) or fallback

    def next_packet(self):
        header = ctypes.POINTER(PcapPacketHeader)()
        data = ctypes.POINTER(ctypes.c_ubyte)()
        status = self.npcap.library.pcap_next_ex(
            self.handle,
            ctypes.byref(header),
            ctypes.byref(data),
        )
        if status == 0:
            return None
        if status == -2:
            raise EOFError
        if status < 0:
            raise NpcapError(self._error("Npcap capture failed"))
        captured_length = header.contents.captured_length
        packet = ctypes.string_at(data, captured_length)
        timestamp = (
            header.contents.timestamp.seconds
            + header.contents.timestamp.microseconds / 1_000_000
        )
        return timestamp, packet

    def close(self):
        if self.handle:
            self.npcap.library.pcap_close(self.handle)
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, _type, _value, _traceback):
        self.close()
