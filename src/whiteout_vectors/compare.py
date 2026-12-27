"""Tree comparison between oracle expectations and adapter observations."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from .model import Capabilities, Node, ObservedNode


def content_sha256(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


@dataclass
class TreeComparison:
    match: bool = True
    path_only: bool = False
    missing: list[str] = field(default_factory=list)
    unexpected: list[str] = field(default_factory=list)
    kind_mismatch: list[dict[str, str]] = field(default_factory=list)
    content_mismatch: list[dict[str, str]] = field(default_factory=list)
    link_mismatch: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "match": self.match,
            "path_only": self.path_only,
            "missing": self.missing,
            "unexpected": self.unexpected,
            "kind_mismatch": self.kind_mismatch,
            "content_mismatch": self.content_mismatch,
            "link_mismatch": self.link_mismatch,
        }

    def summary(self) -> str:
        if self.match:
            return "match"
        parts: list[str] = []
        if self.missing:
            parts.append("missing=" + ",".join(self.missing))
        if self.unexpected:
            parts.append("unexpected=" + ",".join(self.unexpected))
        if self.kind_mismatch:
            parts.append(
                "kind=" + ",".join(f"{d['path']}({d['expected']}->{d['observed']})" for d in self.kind_mismatch)
            )
        if self.content_mismatch:
            parts.append("content=" + ",".join(d["path"] for d in self.content_mismatch))
        if self.link_mismatch:
            parts.append("link=" + ",".join(d["path"] for d in self.link_mismatch))
        return "; ".join(parts) if parts else "mismatch"


def compare_trees(
    expected: dict[str, Node],
    observed: dict[str, ObservedNode],
    capabilities: Capabilities,
) -> TreeComparison:
    """Compare expected oracle tree with an adapter's observed tree.

    ``expected`` maps normalized paths to model.Node objects.  Adapters that
    can only observe paths (``capabilities.kinds is False``) are compared on
    the path set alone.
    """
    result = TreeComparison(path_only=not capabilities.kinds)
    exp_paths = set(expected)
    obs_paths = set(observed)
    result.missing = sorted(exp_paths - obs_paths)
    result.unexpected = sorted(obs_paths - exp_paths)

    for path in sorted(exp_paths & obs_paths):
        exp = expected[path]
        obs = observed[path]
        if capabilities.kinds:
            if obs.kind != exp.kind:
                result.kind_mismatch.append({"path": path, "expected": exp.kind, "observed": str(obs.kind)})
                continue
        if exp.kind == "file" and capabilities.content:
            want = content_sha256(exp.content or "")
            if obs.sha256 is None or obs.sha256 != want:
                result.content_mismatch.append(
                    {"path": path, "expected_sha256": want, "observed_sha256": obs.sha256 or "unavailable"}
                )
        elif exp.kind == "symlink" and capabilities.symlinks:
            if obs.linkname != exp.linkname:
                result.link_mismatch.append(
                    {
                        "path": path,
                        "expected": str(exp.linkname),
                        "observed": str(obs.linkname),
                    }
                )

    result.match = not (
        result.missing or result.unexpected or result.kind_mismatch or result.content_mismatch or result.link_mismatch
    )
    return result
