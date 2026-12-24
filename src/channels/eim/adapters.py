from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal


DispatchBoundary = Literal["thunk_return", "dispatcher_return"]


@dataclass(frozen=True, slots=True)
class EimClientAdapter:
    client_version: str
    observed_file_sha256: str
    dispatcher_offset: int
    dispatcher_signature: tuple[int, ...]
    dispatch_boundary: DispatchBoundary
    dispatch_thunk_offset: int | None = None
    dispatch_thunk_signature: tuple[int, ...] = ()

    def runtime_config(self) -> dict[str, object]:
        return {
            "client_version": self.client_version,
            "dispatcher_offset": self.dispatcher_offset,
            "dispatcher_signature": list(self.dispatcher_signature),
            "dispatch_boundary": self.dispatch_boundary,
            "dispatch_thunk_offset": self.dispatch_thunk_offset,
            "dispatch_thunk_signature": list(self.dispatch_thunk_signature),
        }


_DISPATCHER_PREFIX = (0x55, 0x8D, 0xAC, 0x24)

EIM_CLIENT_ADAPTERS = MappingProxyType(
    {
        "8.16.020": EimClientAdapter(
            client_version="8.16.020",
            observed_file_sha256="950092e1407b4feb76deb7c238fded2f13d48c94c697cb9790e97ab533e9ded7",
            dispatcher_offset=0x332540,
            dispatcher_signature=_DISPATCHER_PREFIX,
            dispatch_boundary="thunk_return",
            dispatch_thunk_offset=0x30F73A,
            dispatch_thunk_signature=(0x8B, 0x44, 0x24, 0x10),
        ),
        "8.17.010": EimClientAdapter(
            client_version="8.17.010",
            observed_file_sha256="55c7c4d80f6d0d84e4c38d4c646c8174f19235302f27996fbc8ae2d7a2300eb5",
            dispatcher_offset=0x359970,
            dispatcher_signature=(
                0x55,
                0x8D,
                0xAC,
                0x24,
                0x3C,
                0xF4,
                0xFF,
                0xFF,
                0x81,
                0xEC,
                0xC4,
                0x0B,
                0x00,
                0x00,
            ),
            dispatch_boundary="dispatcher_return",
        ),
    }
)

SUPPORTED_CLIENT_VERSIONS = tuple(EIM_CLIENT_ADAPTERS)


def adapter_for_client_version(version: str, file_sha256: str = "") -> EimClientAdapter | None:
    adapter = EIM_CLIENT_ADAPTERS.get(str(version or "").strip())
    if adapter is None or str(file_sha256 or "").strip().lower() != adapter.observed_file_sha256:
        return None
    return adapter
