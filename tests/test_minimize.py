"""Minimizer tests using deterministic fake adapters (offline)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from whiteout_vectors.adapters.base import Adapter, AdapterRun
from whiteout_vectors.cases import get_case
from whiteout_vectors.layout import PreparedCase
from whiteout_vectors.minimize import minimize_case
from whiteout_vectors.model import Capabilities, ObservedNode


def _norm(path: str) -> str:
    while path.startswith("./"):
        path = path[2:]
    return path.rstrip("/")


def _tree_from_expected(prepared: PreparedCase, drop: set[str] | None = None) -> dict[str, ObservedNode]:
    drop = drop or set()
    tree: dict[str, ObservedNode] = {}
    for path, node in prepared.expected.tree.items():
        if path in drop:
            continue
        sha = None
        if node.kind == "file":
            sha = hashlib.sha256((node.content or "").encode()).hexdigest()
        tree[path] = ObservedNode(kind=node.kind, sha256=sha, linkname=node.linkname)
    return tree


class FakeAdapter(Adapter):
    name = "fake"
    capabilities = Capabilities()

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    def binary_name(self) -> str:
        return "fake"

    def binary(self, tool_dir=None) -> Path:
        return Path("/bin/true")

    def _detect_version(self, binary: Path) -> str:
        return "fake 0"

    def run(self, prepared: PreparedCase, timeout: float, tool_dir=None) -> AdapterRun:
        return self._fn(prepared)


def test_minimize_reduces_case_preserving_tree_divergence(tmp_path: Path) -> None:
    """Fake the same-layer whiteout bug: drop f whenever .wh.f precedes f in a layer."""

    def fn(prepared: PreparedCase) -> AdapterRun:
        bug = False
        for layer in prepared.case.layers:
            seen_wh = False
            for entry in layer.entries:
                path = _norm(entry.path)
                if path == ".wh.f":
                    seen_wh = True
                elif path == "f" and seen_wh:
                    bug = True
        tree = _tree_from_expected(prepared, drop={"f"} if bug else set())
        return AdapterRun("fake", "fake 0", "tree", tree=tree)

    case = get_case("wh-file-readd-modified")
    result = minimize_case(case, FakeAdapter(fn), tmp_path, timeout=5)
    paths = [e.path for layer in result.case.layers for e in layer.entries]
    assert paths == [".wh.f", "f"]
    assert result.minimized_entries == 2
    assert result.minimized_layers == 1
    assert result.original_entries == 3
    assert result.status == "divergence_must"
    assert result.detail == "missing=f"
    assert result.expected_tree.keys() == {"f"}
    assert result.runs <= 80 and not result.truncated
    payload = result.to_jsonable()
    assert payload["original_case_id"] == "wh-file-readd-modified"
    assert payload["minimized_layer_count"] == 1


def test_minimize_preserves_tool_error_failure_mode(tmp_path: Path) -> None:
    def fn(prepared: PreparedCase) -> AdapterRun:
        error = False
        if len(prepared.case.layers) >= 2:
            for layer in prepared.case.layers:
                seen_file = False
                for entry in layer.entries:
                    path = _norm(entry.path)
                    if path == "f":
                        seen_file = True
                    elif path == ".wh.f" and seen_file:
                        error = True
        if error:
            return AdapterRun("fake", "fake 0", "error", returncode=1, detail="convert whiteout: file exists")
        return AdapterRun("fake", "fake 0", "tree", tree=_tree_from_expected(prepared))

    case = get_case("same-file-then-wh")
    result = minimize_case(case, FakeAdapter(fn), tmp_path, timeout=5)
    assert result.status == "divergence_must"
    assert "file exists" in result.detail
    assert result.minimized_layers == 2
    assert result.minimized_entries == 2  # empty base layer + [f, .wh.f]
    assert [e.path for layer in result.case.layers for e in layer.entries] == ["f", ".wh.f"]


def test_minimize_should_error_case_keeps_invalid_marker(tmp_path: Path) -> None:
    def fn(prepared: PreparedCase) -> AdapterRun:
        # Tool never errors; returns whatever files it sees.
        return AdapterRun("fake", "fake 0", "tree", tree={})

    case = get_case("should-empty-wh-with-other-entries")
    result = minimize_case(case, FakeAdapter(fn), tmp_path, timeout=5)
    entries = [e for layer in result.case.layers for e in layer.entries]
    assert any(e.path.endswith(".wh.") for e in entries)
    assert result.minimized_entries == 1
    assert result.minimized_layers == 1
    assert result.status == "divergence_should"
    assert result.case.label == "SHOULD"


def test_minimize_raises_when_case_does_not_diverge(tmp_path: Path) -> None:
    def fn(prepared: PreparedCase) -> AdapterRun:
        return AdapterRun("fake", "fake 0", "tree", tree=_tree_from_expected(prepared))

    case = get_case("wh-file-root")
    try:
        minimize_case(case, FakeAdapter(fn), tmp_path, timeout=5, max_runs=10)
    except ValueError as exc:
        assert "predicate did not hold" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValueError for non-divergent case")
