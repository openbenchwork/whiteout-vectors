"""Data model for vector cases, layers, entries, and expected/observed trees."""

from __future__ import annotations

import posixpath
from dataclasses import dataclass, field
from typing import Literal

Kind = Literal["file", "dir", "symlink"]
Compression = Literal["gzip", "none", "zstd"]
Label = Literal["MUST", "SHOULD", "unspecified"]


def normalize_path(raw: str) -> str:
    """Normalize a tar entry path to a relative, slash-separated path.

    Returns ``""`` for the root directory (``"."`` or ``"./"``).  Raises
    ``ValueError`` for absolute paths or paths escaping the root.
    """
    p = raw
    while p.startswith("./"):
        p = p[2:]
    if p.startswith("/"):
        raise ValueError(f"absolute path not allowed in layer entry: {raw!r}")
    p = p.rstrip("/")
    if p in ("", "."):
        return ""
    p = posixpath.normpath(p)
    if p == ".." or p.startswith("../") or p.startswith("/"):
        raise ValueError(f"path escapes root: {raw!r}")
    return p


def join_path(directory: str, name: str) -> str:
    """Join a raw directory prefix and a basename, preserving ``./`` style."""
    if directory == "":
        return name
    if directory.endswith("/"):
        return directory + name
    return directory + "/" + name


@dataclass(frozen=True)
class Entry:
    """One tar entry in a layer changeset."""

    path: str
    kind: Kind = "file"
    content: str = ""
    linkname: str | None = None
    mode: int | None = None


@dataclass(frozen=True)
class Layer:
    entries: tuple[Entry, ...] = ()
    compression: Compression = "gzip"


@dataclass(frozen=True)
class Case:
    id: str
    title: str
    label: Label
    clauses: tuple[str, ...]
    rationale: str
    layers: tuple[Layer, ...]
    tags: tuple[str, ...] = ()
    expect_error: bool = False
    notes: str = ""


@dataclass(frozen=True)
class Node:
    kind: Kind
    content: str | None = None
    linkname: str | None = None


@dataclass(frozen=True)
class Expected:
    """Oracle result for a case."""

    outcome: Literal["tree", "error"]
    tree: dict[str, Node] = field(default_factory=dict)
    error: str | None = None


@dataclass(frozen=True)
class ObservedNode:
    """One entry observed in a tool's unpacked output tree."""

    kind: str | None  # "file" | "dir" | "symlink" | "other" | None (path-only)
    sha256: str | None = None
    linkname: str | None = None


@dataclass(frozen=True)
class Capabilities:
    """What an adapter can observe from a tool's output."""

    kinds: bool = True
    content: bool = True
    symlinks: bool = True

    def as_dict(self) -> dict[str, bool]:
        return {"kinds": self.kinds, "content": self.content, "symlinks": self.symlinks}
