"""Count eIM TCP packets across Npcap devices without saving packet data."""

import argparse
import json
import threading
import time

from npcap_live import Npcap, NpcapError


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--seconds", type=float, default=30.0)
    return parser.parse_args()


def capture_device(npcap, device, capture_filter, deadline, result):
    packets = 0
    bytes_seen = 0
    error = None
    try:
        with npcap.open(device["name"], capture_filter) as capture:
            while time.monotonic() < deadline:
                packet = capture.next_packet()
                if packet is not None:
                    packets += 1
                    bytes_seen += len(packet[1])
            link_type = capture.link_type
    except (NpcapError, OSError) as caught:
        error = str(caught)
        link_type = None
    result[device["name"]] = {
        "description": device["description"],
        "link_type": link_type,
        "packets": packets,
        "bytes": bytes_seen,
        "error": error,
    }


def main():
    args = parse_args()
    if not 1 <= args.port <= 65535 or not 0 < args.seconds <= 300:
        raise SystemExit("port or duration is out of range")
    npcap = Npcap()
    devices = npcap.devices()
    result = {}
    deadline = time.monotonic() + args.seconds
    threads = [
        threading.Thread(
            target=capture_device,
            args=(npcap, device, f"tcp port {args.port}", deadline, result),
        )
        for device in devices
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    print(
        "EIM_NPCAP_PROBE "
        + json.dumps(
            {
                "seconds": args.seconds,
                "port": args.port,
                "devices": result,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )


if __name__ == "__main__":
    main()
