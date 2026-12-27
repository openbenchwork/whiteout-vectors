"""Run vector cases against adapters and classify outcomes against the oracle."""

from __future__ import annotations

import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from .adapters import ADAPTERS, get_adapter, resolve_adapter_names
from .adapters.base import Adapter, AdapterRun, sanitize_detail
from .cases import get_case
from .compare import TreeComparison, compare_trees
from .layout import PreparedCase, prepare_case
from .model import Case, Expected, ObservedNode
from .oracle import expected_for_case, format_tree

DIVERGENCE_STATUSES = {"divergence_must", "divergence_should", "observation"}
FAILURE_STATUSES = {"divergence_must", "divergence_should"}
STATUS_ORDER = [
    "pass",
    "divergence_must",
    "divergence_should",
    "observation",
    "unavailable",
]


def status_for_label(label: str) -> str:
    if label == "MUST":
        return "divergence_must"
    if label == "SHOULD":
        return "divergence_should"
    return "observation"


@dataclass
class CaseRun:
    case_id: str
    title: str
    label: str
    clauses: tuple[str, ...]
    adapter: str
    tool_version: str
    expected_outcome: str
    outcome: str  # tool outcome: tree | error | timeout | unavailable
    status: str
    comparison: TreeComparison | None
    detail: str
    returncode: int | None = None
    expected: Expected | None = None
    observed: dict[str, ObservedNode] | None = None
    duration_ms: int = 0

    def to_row(self) -> dict[str, object]:
        """Flat row for CSV/JSON reports (deterministic fields only)."""
        comp = self.comparison
        return {
            "case_id": self.case_id,
            "title": self.title,
            "label": self.label,
            "clauses": " ".join(self.clauses),
            "adapter": self.adapter,
            "tool_version": self.tool_version,
            "expected_outcome": self.expected_outcome,
            "outcome": self.outcome,
            "status": self.status,
            "detail": self.detail,
            "returncode": "" if self.returncode is None else str(self.returncode),
            "missing": ";".join(comp.missing) if comp else "",
            "unexpected": ";".join(comp.unexpected) if comp else "",
            "kind_mismatch": (
                ";".join(f"{d['path']}:{d['expected']}->{d['observed']}" for d in comp.kind_mismatch) if comp else ""
            ),
            "content_mismatch": ";".join(d["path"] for d in comp.content_mismatch) if comp else "",
            "link_mismatch": ";".join(d["path"] for d in comp.link_mismatch) if comp else "",
            "path_only_compare": "yes" if (comp and comp.path_only) else "no",
        }


def classify(
    case: Case,
    expected: Expected,
    run: AdapterRun,
    capabilities,
) -> tuple[str, TreeComparison | None, str]:
    """Return ``(status, comparison, detail)`` for one adapter run."""
    if run.outcome == "unavailable":
        return "unavailable", None, sanitize_detail(run.detail)
    if run.outcome == "timeout":
        return status_for_label(case.label), None, "timeout: " + sanitize_detail(run.detail)
    if run.outcome == "error":
        if expected.outcome == "error":
            return (
                "pass",
                None,
                f"returned error as recommended (exit {run.returncode}): {sanitize_detail(run.detail)}",
            )
        return (
            status_for_label(case.label),
            None,
            f"tool error (exit {run.returncode}): {sanitize_detail(run.detail)}",
        )
    # run.outcome == "tree"
    observed = run.tree or {}
    if expected.outcome == "error":
        listed = ", ".join(sorted(observed)[:12]) or "(empty tree)"
        return (
            status_for_label(case.label),
            None,
            f"returned a tree instead of an error; observed paths: {listed}",
        )
    comp = compare_trees(expected.tree, observed, capabilities)
    if comp.match:
        detail = "match" + (" (path-only compare)" if comp.path_only else "")
        return "pass", comp, detail
    return status_for_label(case.label), comp, comp.summary()


def _run_adapter(
    prepared: PreparedCase,
    adapter: Adapter,
    timeout: float,
    tool_dir: Path | None,
) -> AdapterRun:
    try:
        run = adapter.run(prepared, timeout=timeout, tool_dir=tool_dir)
    except Exception as exc:  # noqa: BLE001 - an adapter crash is a tool/run error, not a test crash
        return AdapterRun(
            adapter.name,
            "unknown",
            "error",
            detail=f"adapter raised {type(exc).__name__}: {exc}",
        )
    return run


def run_single(
    case: Case,
    adapter: Adapter,
    work_dir: Path,
    timeout: float = 60.0,
    tool_dir: Path | None = None,
) -> CaseRun:
    """Run one case against one adapter in a fresh ``work_dir``."""
    expected = expected_for_case(case)
    binary = adapter.binary(tool_dir)
    if binary is None:
        run = adapter.unavailable(tool_dir)
        status, comp, detail = classify(case, expected, run, adapter.capabilities)
        return CaseRun(
            case_id=case.id,
            title=case.title,
            label=case.label,
            clauses=case.clauses,
            adapter=adapter.name,
            tool_version="unavailable",
            expected_outcome=expected.outcome,
            outcome="unavailable",
            status=status,
            comparison=comp,
            detail=detail,
            expected=expected,
        )

    token = uuid.uuid4().hex[:10]
    repo_tag = f"whiteout-vectors.local/{case.id}:t-{token}"
    prepared = prepare_case(case, work_dir, repo_tag)
    import time

    started = time.monotonic()
    run = _run_adapter(prepared, adapter, timeout, tool_dir)
    duration_ms = int((time.monotonic() - started) * 1000)
    status, comp, detail = classify(case, expected, run, adapter.capabilities)
    return CaseRun(
        case_id=case.id,
        title=case.title,
        label=case.label,
        clauses=case.clauses,
        adapter=adapter.name,
        tool_version=run.tool_version,
        expected_outcome=expected.outcome,
        outcome=run.outcome,
        status=status,
        comparison=comp,
        detail=detail,
        returncode=run.returncode,
        expected=expected,
        observed=run.tree if status != "pass" else None,
        duration_ms=duration_ms,
    )


def run_matrix(
    adapter_names: list[str] | None = None,
    case_ids: list[str] | None = None,
    *,
    timeout: float = 60.0,
    tool_dir: Path | None = None,
    work_root: Path | None = None,
    keep_work: bool = False,
    progress: object | None = None,
) -> list[CaseRun]:
    """Run selected cases against selected adapters, returning deterministic-order results."""
    names = resolve_adapter_names(adapter_names)
    adapters = [get_adapter(name) for name in names]
    if case_ids:
        cases = [get_case(cid) for cid in case_ids]
    else:
        from .cases import get_cases

        cases = get_cases()

    import tempfile

    created_root = False
    if work_root is None:
        work_root = Path(tempfile.mkdtemp(prefix="whiteout-vectors-"))
        created_root = True
    else:
        work_root = Path(work_root)
        work_root.mkdir(parents=True, exist_ok=True)

    results: list[CaseRun] = []
    try:
        for case in cases:
            for adapter in adapters:
                case_work = work_root / f"{case.id}--{adapter.name}--{uuid.uuid4().hex[:8]}"
                case_work.mkdir(parents=True, exist_ok=True)
                try:
                    result = run_single(case, adapter, case_work, timeout=timeout, tool_dir=tool_dir)
                finally:
                    if not keep_work:
                        shutil.rmtree(case_work, ignore_errors=True)
                results.append(result)
                if progress is not None and callable(progress):
                    progress(result)
    finally:
        if created_root and not keep_work:
            shutil.rmtree(work_root, ignore_errors=True)
    return results


def summarize_statuses(runs: list[CaseRun]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for run in runs:
        counts[run.status] = counts.get(run.status, 0) + 1
    return dict(sorted(counts.items()))


def expected_tree_text(case: Case) -> str:
    return format_tree(expected_for_case(case).tree)


__all__ = [
    "ADAPTERS",
    "CaseRun",
    "DIVERGENCE_STATUSES",
    "FAILURE_STATUSES",
    "STATUS_ORDER",
    "classify",
    "run_matrix",
    "run_single",
    "status_for_label",
    "summarize_statuses",
]
