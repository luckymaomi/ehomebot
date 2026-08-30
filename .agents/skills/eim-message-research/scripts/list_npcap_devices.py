"""List local Npcap capture devices without starting a packet capture."""

import json

from npcap_live import Npcap, NpcapError


def main():
    try:
        devices = Npcap().devices()
        print(
            "EIM_NPCAP_DEVICES "
            + json.dumps({"count": len(devices), "devices": devices}, ensure_ascii=False)
        )
    except (NpcapError, OSError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()
