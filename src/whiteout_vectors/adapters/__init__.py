"""Registry of real-tool adapters."""

from __future__ import annotations

from .base import Adapter, AdapterRun
from .crane import CraneAdapter
from .docker import DockerAdapter
from .syft import SyftAdapter
from .umoci import UmociAdapter

DEFAULT_ADAPTER_ORDER = ("umoci", "docker", "crane", "syft")

ADAPTERS: dict[str, Adapter] = {
    "umoci": UmociAdapter(),
    "docker": DockerAdapter(),
    "crane": CraneAdapter(),
    "syft": SyftAdapter(),
}


def get_adapter(name: str) -> Adapter:
    try:
        return ADAPTERS[name]
    except KeyError as exc:
        raise KeyError(f"unknown adapter {name!r}; available: {', '.join(ADAPTERS)}") from exc


def resolve_adapter_names(names: list[str] | None) -> list[str]:
    if not names or names == ["all"]:
        return list(DEFAULT_ADAPTER_ORDER)
    resolved: list[str] = []
    for name in names:
        if name == "all":
            for default in DEFAULT_ADAPTER_ORDER:
                if default not in resolved:
                    resolved.append(default)
            continue
        get_adapter(name)
        if name not in resolved:
            resolved.append(name)
    return resolved


__all__ = [
    "ADAPTERS",
    "DEFAULT_ADAPTER_ORDER",
    "Adapter",
    "AdapterRun",
    "CraneAdapter",
    "DockerAdapter",
    "SyftAdapter",
    "UmociAdapter",
    "get_adapter",
    "resolve_adapter_names",
]
