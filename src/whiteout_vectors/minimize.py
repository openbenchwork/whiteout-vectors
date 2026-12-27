"""Greedy delta-debugging minimizer for divergent case/adapter pairs."""

from __future__ import annotations

import posixpath
import shutil
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from .adapters.base import Adapter
from .model import Case, Layer, Node, ObservedNode, normalize_path
from .oracle import classify_marker, expected_for_case
from .runner import DIVERGENCE_STATUSES, CaseRun, run_single


@dataclass
class MinimizeResult:
    case_id: str
    adapter: str
    tool_version: str
    label: str
    original_layers: int
    original_entries: int
    minimized_layers: int
    minimized_entries: int
    runs: int
    status: str
    detail: str
    case: Case
    expected_tree: dict[str, Node]
    observed_tree: dict[str, ObservedNode] | None
    comparison: dict[str, object] | None
    truncated: bool = False

    def to_jsonable(self) -> dict[str, object]:
        layers = []
        for layer in self.case.layers:
            layers.append(
                {
                    "compression": layer.compression,
                    "entries": [
                        {
                            "path": e.path,
                            "kind": e.kind,
                            **({"content": e.content} if e.kind == "file" else {}),
                            **({"linkname": e.linkname} if e.kind == "symlink" else {}),
                        }
                        for e in layer.entries
                    ],
                }
            )
        return {
            "original_case_id": self.case_id,
            "adapter": self.adapter,
            "tool_version": self.tool_version,
            "label": self.label,
            "original_layer_count": self.original_layers,
            "original_entry_count": self.original_entries,
            "minimized_layer_count": self.minimized_layers,
            "minimized_entry_count": self.minimized_entries,
            "adapter_runs": self.runs,
            "truncated": self.truncated,
            "status_after_minimization": self.status,
            "detail": self.detail,
            "layers": layers,
            "expected_tree": {
                p: {"kind": n.kind, "content": n.content, "linkname": n.linkname}
                for p, n in sorted(self.expected_tree.items())
            },
            "observed_tree": (
                {
                    p: {"kind": n.kind, "sha256": n.sha256, "linkname": n.linkname}
                    for p, n in sorted(self.observed_tree.items())
                }
                if self.observed_tree is not None
                else None
            ),
            "comparison": self.comparison,
        }


def _has_invalid_marker(case: Case) -> bool:
    for layer in case.layers:
        for entry in layer.entries:
            marker = classify_marker(normalize_path(entry.path))
            if marker is not None and marker.kind == "invalid":
                return True
    return False


def _entry_count(layers: tuple[Layer, ...]) -> int:
    return sum(len(layer.entries) for layer in layers)


def _structurally_explicit(case: Case) -> bool:
    """Keep every parent directory explicitly present as a tar dir entry.

    Without this guard the minimizer can delete directory entries and reduce a
    real bug to a representation mismatch (the oracle synthesizes implicit
    parent directories; tar-replay tools such as crane do not emit directory
    headers they never saw).  The vector corpus obeys the same rule.
    """
    explicit_dirs: set[str] = set()
    for layer in case.layers:
        norm = [(normalize_path(entry.path), entry) for entry in layer.entries]
        layer_dirs = {path for path, entry in norm if entry.kind == "dir"}
        known_dirs = explicit_dirs | layer_dirs
        for path, _entry in norm:
            parent = posixpath.dirname(path)
            if parent and parent not in known_dirs:
                return False
        explicit_dirs |= layer_dirs
    return True


def minimize_case(
    case: Case,
    adapter: Adapter,
    work_root: Path,
    *,
    timeout: float = 45.0,
    tool_dir: Path | None = None,
    max_runs: int = 80,
    initial: CaseRun | None = None,
) -> MinimizeResult:
    """Shrink a divergent case while preserving adapter divergence.

    Greedy one-unit deletion passes over layers, then entries, then file
    content, repeated until a fixpoint or ``max_runs`` adapter invocations.
    For SHOULD-error cases at least one invalid ``.wh.`` marker is kept by
    construction, and the predicate is "tool still does not return an error".
    """
    work_root = Path(work_root)
    work_root.mkdir(parents=True, exist_ok=True)
    runs = 0
    # Preserve the failure mode: a tool error stays a tool error, a tree
    # mismatch stays a tree mismatch, and a SHOULD-error case stays "returned
    # a tree instead of error".  This avoids reducing an unpack failure to an
    # unrelated smaller mismatch.
    kind: str | None = None
    if initial is not None and initial.status in DIVERGENCE_STATUSES:
        if case.expect_error:
            kind = "should_tree"
        elif initial.outcome in ("error", "timeout"):
            kind = initial.outcome
        else:
            kind = "tree"

    def same_mode(run: CaseRun) -> bool:
        if case.expect_error:
            return run.outcome == "tree" and run.status in DIVERGENCE_STATUSES
        if run.status not in DIVERGENCE_STATUSES:
            return False
        if kind == "error":
            return run.outcome == "error"
        if kind == "timeout":
            return run.outcome == "timeout"
        if kind == "tree":
            return run.outcome == "tree"
        return True

    def predicate(layers: tuple[Layer, ...]) -> CaseRun | None:
        nonlocal runs, kind
        candidate = replace(case, layers=layers)
        if not _structurally_explicit(candidate):
            return None
        if case.expect_error and not _has_invalid_marker(candidate):
            return None
        expected = expected_for_case(candidate)
        if not case.expect_error and expected.outcome != "tree":
            return None
        if runs >= max_runs:
            return None
        work = work_root / f"min-{case.id}-{adapter.name}-{uuid.uuid4().hex[:8]}"
        work.mkdir(parents=True, exist_ok=True)
        try:
            run = run_single(candidate, adapter, work, timeout=timeout, tool_dir=tool_dir)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        runs += 1
        if kind is None:
            if case.expect_error:
                kind = "should_tree"
            elif run.outcome in ("error", "timeout"):
                kind = run.outcome
            else:
                kind = "tree"
        if same_mode(run):
            return run
        return None

    layers_list = [Layer(tuple(layer.entries), layer.compression) for layer in case.layers]
    if initial is not None and initial.status in DIVERGENCE_STATUSES:
        best_run = initial
    else:
        best_run = predicate(tuple(layers_list))
    if best_run is None:
        raise ValueError(f"{case.id} / {adapter.name}: divergence predicate did not hold initially")

    truncated = False
    changed = True
    while changed and runs < max_runs:
        changed = False
        # 1. try removing whole layers (keep at least one layer)
        i = 0
        while i < len(layers_list) and len(layers_list) > 1 and runs < max_runs:
            candidate_layers = layers_list[:i] + layers_list[i + 1 :]
            run = predicate(tuple(candidate_layers))
            if run is not None:
                layers_list = candidate_layers
                best_run = run
                changed = True
            else:
                i += 1
        # 2. try removing single entries
        for li in range(len(layers_list)):
            ei = 0
            while ei < len(layers_list[li].entries) and runs < max_runs:
                entries = list(layers_list[li].entries)
                removed = entries.pop(ei)
                new_layer = Layer(tuple(entries), layers_list[li].compression)
                candidate_layers = layers_list[:li] + [new_layer] + layers_list[li + 1 :]
                run = predicate(tuple(candidate_layers))
                if run is not None:
                    layers_list = candidate_layers
                    best_run = run
                    changed = True
                else:
                    ei += 1
                _ = removed
        # 3. drop layers that became empty
        i = 0
        while i < len(layers_list) and len(layers_list) > 1 and runs < max_runs:
            if not layers_list[i].entries:
                candidate_layers = layers_list[:i] + layers_list[i + 1 :]
                run = predicate(tuple(candidate_layers))
                if run is not None:
                    layers_list = candidate_layers
                    best_run = run
                    changed = True
                    continue
            i += 1
    if runs >= max_runs:
        truncated = True

    # 4. shrink non-empty file contents to a single byte
    for li in range(len(layers_list)):
        entries = list(layers_list[li].entries)
        for ei, entry in enumerate(entries):
            if entry.kind != "file" or len(entry.content) <= 1:
                continue
            marker = classify_marker(normalize_path(entry.path))
            if marker is not None:
                continue
            if runs >= max_runs:
                truncated = True
                break
            shrunk = replace(entry, content="x")
            candidate_entries = entries[:ei] + [shrunk] + entries[ei + 1 :]
            new_layer = Layer(tuple(candidate_entries), layers_list[li].compression)
            candidate_layers = layers_list[:li] + [new_layer] + layers_list[li + 1 :]
            run = predicate(tuple(candidate_layers))
            if run is not None:
                entries = candidate_entries
                layers_list = candidate_layers
                best_run = run

    final_case = replace(case, id=f"{case.id}--minimized", layers=tuple(layers_list))
    expected = expected_for_case(final_case)
    return MinimizeResult(
        case_id=case.id,
        adapter=adapter.name,
        tool_version=best_run.tool_version,
        label=case.label,
        original_layers=len(case.layers),
        original_entries=_entry_count(case.layers),
        minimized_layers=len(layers_list),
        minimized_entries=_entry_count(tuple(layers_list)),
        runs=runs,
        status=best_run.status,
        detail=best_run.detail,
        case=final_case,
        expected_tree=expected.tree if expected.outcome == "tree" else {},
        observed_tree=best_run.observed,
        comparison=best_run.comparison.as_dict() if best_run.comparison else None,
        truncated=truncated,
    )
