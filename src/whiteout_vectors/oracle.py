"""Expected-tree oracle derived from the OCI image-spec layer rules.

The oracle is deliberately small and explicit.  For each layer it applies:
  1. validation of ``.wh.`` empty-basename markers (invalid -> error outcome);
  2. opaque whiteout markers (``.wh..wh..opq``) to the tree built by lower layers,
     removing every descendant of the marker's directory and ensuring the
     directory exists;
  3. explicit whiteout markers (``.wh.<name>``) to the tree built by lower
     layers only, removing the named path (and its subtree if it is a directory);
  4. all other tar entries, in tar order, using the OCI "changeset over existing
     files" rules.

Whiteout markers never enter the resulting tree, and markers in a layer only
ever modify the tree produced by earlier layers.  This models the spec's
same-layer rule (L252) and the opaque-ordering rule (L336) directly instead of
mimicking any streaming tar extractor.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from typing import Literal

from .model import Case, Entry, Expected, Layer, Node, normalize_path

OPAQUE_MARKER = ".wh..wh..opq"
WHITEOUT_PREFIX = ".wh."


class OracleError(Exception):
    """Raised when a layer has a structure the oracle refuses to guess about."""


@dataclass(frozen=True)
class Marker:
    kind: Literal["opaque", "explicit", "invalid"]
    directory: str  # normalized directory containing the marker
    target: str | None  # normalized target path for explicit markers
    raw_path: str


def classify_marker(path: str) -> Marker | None:
    """Classify a normalized entry path as a whiteout marker, or ``None``."""
    base = posixpath.basename(path)
    directory = posixpath.dirname(path)
    if base == OPAQUE_MARKER:
        return Marker("opaque", directory, None, path)
    if base == ".wh.":
        return Marker("invalid", directory, None, path)
    if base.startswith(WHITEOUT_PREFIX):
        target_name = base[len(WHITEOUT_PREFIX) :]
        if target_name in ("", ".", ".."):
            return Marker("invalid", directory, None, path)
        target = join_norm(directory, target_name)
        return Marker("explicit", directory, target, path)
    return None


def join_norm(directory: str, name: str) -> str:
    return f"{directory}/{name}" if directory else name


def _ensure_dir(tree: dict[str, Node], path: str) -> None:
    """Ensure ``path`` and its ancestors exist as directories."""
    if path == "":
        return
    parts = path.split("/")
    current = ""
    for part in parts:
        current = f"{current}/{part}" if current else part
        existing = tree.get(current)
        if existing is None:
            tree[current] = Node("dir")
        elif existing.kind != "dir":
            raise OracleError(f"cannot create directory {current!r}: exists as {existing.kind}")


def _remove_subtree(tree: dict[str, Node], path: str) -> None:
    if path == "":
        tree.clear()
        return
    tree.pop(path, None)
    prefix = path + "/"
    for key in [k for k in tree if k.startswith(prefix)]:
        del tree[key]


def _apply_opaque(tree: dict[str, Node], directory: str) -> None:
    if directory == "":
        tree.clear()
        return
    prefix = directory + "/"
    for key in [k for k in tree if k.startswith(prefix)]:
        del tree[key]
    _ensure_dir(tree, directory)


def _apply_explicit_whiteout(tree: dict[str, Node], target: str) -> None:
    _remove_subtree(tree, target)


def _apply_addition(tree: dict[str, Node], path: str, entry: Entry) -> None:
    if path == "":
        if entry.kind == "dir":
            return
        raise OracleError(f"non-directory entry for root path: {entry.path!r}")
    parent = posixpath.dirname(path)
    _ensure_dir(tree, parent)
    existing = tree.get(path)
    if entry.kind == "dir":
        if existing is not None and existing.kind == "dir":
            # Attributes are not part of the tree oracle; children are kept.
            return
        _remove_subtree(tree, path)
        tree[path] = Node("dir")
        return
    # file or symlink: existing path is removed before recreating.
    _remove_subtree(tree, path)
    if entry.kind == "file":
        tree[path] = Node("file", content=entry.content)
    elif entry.kind == "symlink":
        if entry.linkname is None:
            raise OracleError(f"symlink entry without linkname: {entry.path!r}")
        tree[path] = Node("symlink", linkname=entry.linkname)
    else:  # pragma: no cover - guarded by Literal typing
        raise OracleError(f"unknown entry kind: {entry.kind!r}")


def apply_layer(tree: dict[str, Node], layer: Layer) -> None:
    """Apply one layer changeset to ``tree`` in place."""
    markers: list[tuple[Marker, Entry]] = []
    additions: list[tuple[str, Entry]] = []
    for entry in layer.entries:
        path = normalize_path(entry.path)
        marker = classify_marker(path)
        if marker is None:
            additions.append((path, entry))
        else:
            if entry.kind != "file" or entry.content != "":
                raise OracleError(f"whiteout marker {entry.path!r} must be an empty regular file in these vectors")
            markers.append((marker, entry))

    for marker, _entry in markers:
        if marker.kind == "invalid":
            raise OracleError(f"invalid whiteout entry (empty basename): {marker.raw_path!r}")

    # Opaque whiteouts are applied first, regardless of tar ordering.
    for marker, _entry in markers:
        if marker.kind == "opaque":
            _apply_opaque(tree, marker.directory)

    # Explicit whiteouts apply to lower/parent layers only.
    for marker, _entry in markers:
        if marker.kind == "explicit":
            assert marker.target is not None
            _apply_explicit_whiteout(tree, marker.target)

    # Same-layer additions happen after whiteouts and are never hidden by them.
    for path, entry in additions:
        _apply_addition(tree, path, entry)


def expected_for_case(case: Case) -> Expected:
    """Compute the expected outcome and tree for a case."""
    tree: dict[str, Node] = {}
    try:
        for layer in case.layers:
            apply_layer(tree, layer)
    except OracleError as exc:
        return Expected(outcome="error", tree={}, error=str(exc))
    return Expected(outcome="tree", tree=tree)


def tree_to_jsonable(tree: dict[str, Node]) -> dict[str, dict[str, str | None]]:
    """Serialize an expected tree in a stable, human-readable shape."""
    out: dict[str, dict[str, str | None]] = {}
    for path in sorted(tree):
        node = tree[path]
        item: dict[str, str | None] = {"kind": node.kind}
        if node.kind == "file":
            item["content"] = node.content or ""
        elif node.kind == "symlink":
            item["linkname"] = node.linkname
        out[path] = item
    return out


def format_tree(tree: dict[str, Node]) -> str:
    """Render a tree as sorted text lines, e.g. ``d/file (file: 'hello')``."""
    lines: list[str] = []
    for path in sorted(tree):
        node = tree[path]
        if node.kind == "dir":
            lines.append(f"{path}/")
        elif node.kind == "symlink":
            lines.append(f"{path} -> {node.linkname}")
        else:
            lines.append(f"{path} = {node.content!r}")
    return "\n".join(lines) if lines else "(empty)"
