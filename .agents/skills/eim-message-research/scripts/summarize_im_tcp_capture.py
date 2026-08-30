"""Summarize an external PktMon pcapng capture for the eIM TCP connection."""

import argparse
import datetime as dt
import ipaddress
import json
import struct
from pathlib import Path

from im_tcp_protocol import LOGIN_ENVELOPE_BYTES


PCAPNG_SECTION = 0x0A0D0D0A
PCAPNG_INTERFACE = 0x00000001
PCAPNG_ENHANCED_PACKET = 0x00000006
LINKTYPE_ETHERNET = 1
LINKTYPE_RAW = 101


class CaptureError(RuntimeError):
    pass


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="External .pcapng capture")
    parser.add_argument("--port", type=int, required=True, help="eIM server TCP port")
    parser.add_argument("--local-address", help="Optional local IP address filter")
    parser.add_argument("--remote-address", help="Optional remote IP address filter")
    parser.add_argument(
        "--contains",
        action="append",
        default=[],
        help="UTF-8 marker to search for in reassembled payloads",
    )
    parser.add_argument(
        "--show-payload",
        action="store_true",
        help="Print payload hex; output can contain sensitive message material",
    )
    parser.add_argument(
        "--payload-limit",
        type=int,
        default=256,
        help="Maximum payload bytes per printed segment; zero means all",
    )
    return parser.parse_args()


def choose_section_endian(length_bytes, byte_order_magic):
    if byte_order_magic == b"\x4d\x3c\x2b\x1a":
        return "<", struct.unpack("<I", length_bytes)[0]
    if byte_order_magic == b"\x1a\x2b\x3c\x4d":
        return ">", struct.unpack(">I", length_bytes)[0]
    raise CaptureError("Invalid pcapng byte-order magic")


def blocks(path):
    endian = None
    with path.open("rb") as stream:
        while True:
            header = stream.read(12)
            if not header:
                return
            if len(header) != 12:
                raise CaptureError("Truncated pcapng block header")
            raw_type, raw_length, prefix = header[:4], header[4:8], header[8:12]
            if raw_type == struct.pack("<I", PCAPNG_SECTION):
                endian, total_length = choose_section_endian(raw_length, prefix)
                block_type = PCAPNG_SECTION
            else:
                if endian is None:
                    raise CaptureError("pcapng does not begin with a section header")
                block_type = struct.unpack(endian + "I", raw_type)[0]
                total_length = struct.unpack(endian + "I", raw_length)[0]
            if total_length < 12 or total_length % 4:
                raise CaptureError(f"Invalid pcapng block length: {total_length}")
            remainder = stream.read(total_length - 12)
            if len(remainder) != total_length - 12:
                raise CaptureError("Truncated pcapng block")
            body = prefix + remainder[:-4]
            trailing_length = struct.unpack(endian + "I", remainder[-4:])[0]
            if trailing_length != total_length:
                raise CaptureError("pcapng block length footer mismatch")
            yield endian, block_type, body


def options(endian, raw):
    result = {}
    offset = 0
    while offset + 4 <= len(raw):
        code, length = struct.unpack_from(endian + "HH", raw, offset)
        offset += 4
        if code == 0:
            break
        value = raw[offset : offset + length]
        result.setdefault(code, []).append(value)
        offset += (length + 3) & ~3
    return result


def timestamp_resolution(interface_options):
    values = interface_options.get(9)
    if not values or not values[0]:
        return 1e-6
    value = values[0][0]
    if value & 0x80:
        return 2 ** -(value & 0x7F)
    return 10 ** -value


def ip_offset(packet, link_type):
    if packet and packet[0] >> 4 in (4, 6):
        return 0
    if link_type == LINKTYPE_RAW:
        return None
    if link_type != LINKTYPE_ETHERNET:
        return None

    if len(packet) >= 14:
        protocol = struct.unpack_from("!H", packet, 12)[0]
        offset = 14
        while protocol in (0x8100, 0x88A8):
            if len(packet) < offset + 4:
                return None
            protocol = struct.unpack_from("!H", packet, offset + 2)[0]
            offset += 4
        if protocol in (0x0800, 0x86DD):
            return offset

    # PktMon can place raw IP, Ethernet, and 802.11+SNAP records in one IDB.
    snap = packet.find(b"\xaa\xaa\x03\x00\x00\x00\x08\x00")
    if snap >= 0 and snap + 8 < len(packet) and packet[snap + 8] >> 4 == 4:
        return snap + 8
    snap = packet.find(b"\xaa\xaa\x03\x00\x00\x00\x86\xdd")
    if snap >= 0 and snap + 8 < len(packet) and packet[snap + 8] >> 4 == 6:
        return snap + 8
    return None


def ipv6_tcp_offset(packet, offset):
    if len(packet) < offset + 40:
        return None
    payload_length = struct.unpack_from("!H", packet, offset + 4)[0]
    next_header = packet[offset + 6]
    cursor = offset + 40
    packet_end = min(len(packet), cursor + payload_length)
    while next_header in (0, 43, 44, 60, 51):
        if next_header == 44:
            if cursor + 8 > packet_end:
                return None
            next_header = packet[cursor]
            cursor += 8
        elif next_header == 51:
            if cursor + 2 > packet_end:
                return None
            extension_length = (packet[cursor + 1] + 2) * 4
            next_header = packet[cursor]
            cursor += extension_length
        else:
            if cursor + 2 > packet_end:
                return None
            extension_length = (packet[cursor + 1] + 1) * 8
            next_header = packet[cursor]
            cursor += extension_length
        if cursor > packet_end:
            return None
    return (cursor, packet_end) if next_header == 6 else None


def parse_tcp_packet(packet, link_type):
    offset = ip_offset(packet, link_type)
    if offset is None:
        return None

    version = packet[offset] >> 4
    if version == 4:
        if len(packet) < offset + 20:
            return None
        header_length = (packet[offset] & 0x0F) * 4
        total_length = struct.unpack_from("!H", packet, offset + 2)[0]
        if header_length < 20 or len(packet) < offset + header_length:
            return None
        if packet[offset + 9] != 6:
            return None
        fragment = struct.unpack_from("!H", packet, offset + 6)[0]
        if fragment & 0x1FFF:
            return None
        source_ip = str(ipaddress.IPv4Address(packet[offset + 12 : offset + 16]))
        destination_ip = str(ipaddress.IPv4Address(packet[offset + 16 : offset + 20]))
        tcp_offset = offset + header_length
        ip_end = min(len(packet), offset + total_length)
    elif version == 6:
        result = ipv6_tcp_offset(packet, offset)
        if result is None:
            return None
        tcp_offset, ip_end = result
        source_ip = str(ipaddress.IPv6Address(packet[offset + 8 : offset + 24]))
        destination_ip = str(ipaddress.IPv6Address(packet[offset + 24 : offset + 40]))
    else:
        return None
    if ip_end < tcp_offset + 20:
        return None
    source_port, destination_port, sequence, acknowledgment = struct.unpack_from(
        "!HHII", packet, tcp_offset
    )
    tcp_header_length = (packet[tcp_offset + 12] >> 4) * 4
    if tcp_header_length < 20 or tcp_offset + tcp_header_length > ip_end:
        return None
    flags = packet[tcp_offset + 13]
    payload = packet[tcp_offset + tcp_header_length : ip_end]
    return {
        "source_ip": source_ip,
        "source_port": source_port,
        "destination_ip": destination_ip,
        "destination_port": destination_port,
        "sequence": sequence,
        "acknowledgment": acknowledgment,
        "flags": flags,
        "payload": payload,
    }


def read_segments(path, port, local_address=None, remote_address=None):
    interfaces = []
    segments = []
    packet_count = 0
    for endian, block_type, body in blocks(path):
        if block_type == PCAPNG_SECTION:
            interfaces.clear()
        elif block_type == PCAPNG_INTERFACE:
            if len(body) < 8:
                raise CaptureError("Truncated pcapng interface block")
            link_type = struct.unpack_from(endian + "H", body, 0)[0]
            interface_options = options(endian, body[8:])
            interfaces.append((link_type, timestamp_resolution(interface_options)))
        elif block_type == PCAPNG_ENHANCED_PACKET:
            if len(body) < 20:
                raise CaptureError("Truncated pcapng enhanced packet block")
            interface_id, timestamp_high, timestamp_low, captured_length = struct.unpack_from(
                endian + "IIII", body, 0
            )
            if interface_id >= len(interfaces):
                raise CaptureError("pcapng packet references an unknown interface")
            packet = body[20 : 20 + captured_length]
            packet_count += 1
            link_type, resolution = interfaces[interface_id]
            parsed = parse_tcp_packet(packet, link_type)
            if parsed is None:
                continue
            if port not in (parsed["source_port"], parsed["destination_port"]):
                continue
            endpoints = {parsed["source_ip"], parsed["destination_ip"]}
            if local_address and local_address not in endpoints:
                continue
            if remote_address and remote_address not in endpoints:
                continue
            ticks = (timestamp_high << 32) | timestamp_low
            parsed["timestamp"] = ticks * resolution
            parsed["direction"] = "inbound" if parsed["source_port"] == port else "outbound"
            segments.append(parsed)
    return packet_count, segments


def unique_payload_segments(segments):
    seen = set()
    result = []
    for segment in segments:
        payload = segment["payload"]
        if not payload:
            continue
        key = (
            segment["direction"],
            segment["source_ip"],
            segment["source_port"],
            segment["destination_ip"],
            segment["destination_port"],
            segment["sequence"],
            payload,
        )
        if key not in seen:
            seen.add(key)
            result.append(segment)
    return result


def reassembled_payloads(segments):
    flows = {}
    for segment in segments:
        key = (
            segment["direction"],
            segment["source_ip"],
            segment["source_port"],
            segment["destination_ip"],
            segment["destination_port"],
        )
        flows.setdefault(key, {})[segment["sequence"]] = segment["payload"]
    return {key: b"".join(parts[index] for index in sorted(parts)) for key, parts in flows.items()}


def application_frames(payload):
    frames = []
    offset = 0
    while offset + 6 <= len(payload):
        opcode = payload[offset]
        declared_length = struct.unpack_from(">I", payload, offset + 1)[0]
        if declared_length < 6 or offset + declared_length > len(payload):
            break
        header_value = None
        login_envelope_bytes = 0
        if opcode == 0x65:
            ciphertext_offset = 5 + LOGIN_ENVELOPE_BYTES + 1
            if declared_length < ciphertext_offset:
                break
            header_kind = "login_envelope"
            login_envelope_bytes = LOGIN_ENVELOPE_BYTES
            plaintext_remainder = payload[offset + 5 + LOGIN_ENVELOPE_BYTES]
            message_type = None
        elif opcode in (0x64, 0x66, 0x67):
            ciphertext_offset = 6
            header_value = payload[offset + 5]
            header_kind = "plaintext_remainder"
            plaintext_remainder = header_value
            message_type = None
        else:
            ciphertext_offset = 6
            header_value = payload[offset + 5]
            header_kind = "unknown"
            plaintext_remainder = None
            message_type = None
        encrypted_length = declared_length - ciphertext_offset
        if plaintext_remainder is None:
            plaintext_length = None
        elif plaintext_remainder == 0:
            plaintext_length = encrypted_length
        elif plaintext_remainder <= 15 and encrypted_length >= 16:
            plaintext_length = encrypted_length - 16 + plaintext_remainder
        else:
            plaintext_length = None
        frames.append(
            {
                "opcode": opcode,
                "header_kind": header_kind,
                "header_value": header_value,
                "plaintext_remainder": plaintext_remainder,
                "plaintext_length": plaintext_length,
                "message_type": message_type,
                "declared_length": declared_length,
                "ciphertext_offset": ciphertext_offset,
                "encrypted_length": encrypted_length,
                "block_aligned": encrypted_length % 16 == 0,
                "login_envelope_bytes": login_envelope_bytes,
                "bytes": payload[offset : offset + declared_length],
            }
        )
        offset += declared_length
    return frames, offset


def frame_summary(segments):
    summary = {}
    for direction in ("outbound", "inbound"):
        selected = [segment for segment in segments if segment["direction"] == direction]
        frames = []
        unparsed_bytes = 0
        exact_segments = 0
        for segment in selected:
            parsed, consumed = application_frames(segment["payload"])
            frames.extend(parsed)
            unparsed_bytes += len(segment["payload"]) - consumed
            if parsed and consumed == len(segment["payload"]):
                exact_segments += 1
        layout_counts = {}
        for frame in frames:
            if frame["header_kind"] in ("plaintext_remainder", "login_envelope"):
                detail = f"plaintext_remainder={frame['plaintext_remainder']}"
            else:
                detail = f"header_value=0x{frame['header_value']:02x}"
            key = f"opcode=0x{frame['opcode']:02x},{detail}"
            layout_counts[key] = layout_counts.get(key, 0) + 1
        summary[direction] = {
            "frames": len(frames),
            "layouts": layout_counts,
            "exact_payload_segments": exact_segments,
            "unparsed_bytes": unparsed_bytes,
        }
    return summary


def iso_timestamp(value):
    try:
        return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def main():
    args = parse_args()
    capture = args.capture.resolve()
    if not capture.is_file():
        raise SystemExit(f"Capture not found: {capture}")
    if capture.suffix.lower() != ".pcapng":
        raise SystemExit("Capture must use the .pcapng extension")

    for value in (args.local_address, args.remote_address):
        if value:
            try:
                ipaddress.ip_address(value)
            except ValueError as error:
                raise SystemExit(f"Invalid IP address filter: {value}") from error

    packet_count, all_segments = read_segments(
        capture, args.port, args.local_address, args.remote_address
    )
    payload_segments = unique_payload_segments(all_segments)
    flows = reassembled_payloads(payload_segments)
    by_direction = {}
    for direction in ("outbound", "inbound"):
        selected = [item for item in payload_segments if item["direction"] == direction]
        by_direction[direction] = {
            "segments": len(selected),
            "payload_bytes": sum(len(item["payload"]) for item in selected),
        }

    marker_results = {}
    for marker in args.contains:
        needle = marker.encode("utf-8")
        marker_results[marker] = sum(payload.count(needle) for payload in flows.values())

    summary = {
        "capture": str(capture),
        "packets": packet_count,
        "tcp_packets_on_port": len(all_segments),
        "unique_payload_segments": len(payload_segments),
        "directions": by_direction,
        "application_frames": frame_summary(payload_segments),
        "flows": len(flows),
        "plaintext_markers": marker_results,
    }
    print("EIM_TCP_SUMMARY " + json.dumps(summary, ensure_ascii=False, separators=(",", ":")))

    if args.show_payload:
        for segment in payload_segments:
            payload = segment["payload"]
            frames, consumed = application_frames(payload)
            shown = payload if args.payload_limit == 0 else payload[: args.payload_limit]
            record = {
                "timestamp": iso_timestamp(segment["timestamp"]),
                "direction": segment["direction"],
                "source": f"{segment['source_ip']}:{segment['source_port']}",
                "destination": f"{segment['destination_ip']}:{segment['destination_port']}",
                "sequence": segment["sequence"],
                "acknowledgment": segment["acknowledgment"],
                "flags": segment["flags"],
                "payload_bytes": len(payload),
                "payload_hex": shown.hex(),
                "payload_truncated": len(shown) != len(payload),
                "frame_opcodes": [f"0x{frame['opcode']:02x}" for frame in frames],
                "frame_header_kinds": [frame["header_kind"] for frame in frames],
                "frame_header_values": [frame["header_value"] for frame in frames],
                "frame_lengths": [frame["declared_length"] for frame in frames],
                "encrypted_lengths": [frame["encrypted_length"] for frame in frames],
                "plaintext_remainders": [
                    frame["plaintext_remainder"] for frame in frames
                ],
                "plaintext_lengths": [frame["plaintext_length"] for frame in frames],
                "message_types": [frame["message_type"] for frame in frames],
                "login_envelope_bytes": [
                    frame["login_envelope_bytes"] for frame in frames
                ],
                "ciphertext_offsets": [
                    frame["ciphertext_offset"] for frame in frames
                ],
                "block_aligned": [frame["block_aligned"] for frame in frames],
                "unparsed_payload_bytes": len(payload) - consumed,
            }
            print("EIM_TCP_SEGMENT " + json.dumps(record, separators=(",", ":")))


if __name__ == "__main__":
    main()
