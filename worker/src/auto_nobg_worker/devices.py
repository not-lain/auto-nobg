"""Device discovery and selection: cuda > mps > cpu, fp16 only on cuda."""

from __future__ import annotations

from collections.abc import Callable


def available_devices() -> list[str]:
    import torch

    devices = []
    if torch.cuda.is_available():
        devices.append("cuda")
    if torch.backends.mps.is_available():
        devices.append("mps")
    devices.append("cpu")
    return devices


def gpu_name() -> str | None:
    import torch

    if torch.cuda.is_available():
        return torch.cuda.get_device_name(0)
    if torch.backends.mps.is_available():
        return "Apple GPU (MPS)"
    return None


def resolve_device(requested: str, warn: Callable[[str], None]) -> str:
    devices = available_devices()
    if requested == "auto":
        return devices[0]
    if requested in devices:
        return requested
    warn(f"{requested.upper()} unavailable, falling back to {devices[0].upper()}")
    return devices[0]


def use_half(requested: bool, device: str) -> bool:
    return requested and device == "cuda"
