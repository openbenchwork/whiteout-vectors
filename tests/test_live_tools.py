"""Live tests against real OCI tools (umoci, Docker Engine, crane, Syft).

Run with:  uv run pytest -m live
Tools are pinned and installed by experiments/fetch_tools.sh; Docker Engine
must be available on PATH.  These tests fail (never skip) when the live
environment is missing.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from whiteout_vectors.adapters import get_adapter
from whiteout_vectors.cases import get_case, get_cases
from whiteout_vectors.minimize import minimize_case
from whiteout_vectors.runner import CaseRun, run_matrix

pytestmark = pytest.mark.live

LIVE_ADAPTERS = ("umoci", "docker", "crane", "syft")


@pytest.fixture(scope="session")
def matrix(tool_dir: Path) -> list[CaseRun]:
    return run_matrix(list(LIVE_ADAPTERS), timeout=90.0, tool_dir=tool_dir)


def _one(matrix: list[CaseRun], case_id: str, adapter: str) -> CaseRun:
    for run in matrix:
        if run.case_id == case_id and run.adapter == adapter:
            return run
    raise AssertionError(f"missing result for {case_id}/{adapter}")


def test_live_matrix_all_adapters_complete(matrix: list[CaseRun]) -> None:
    cases = get_cases()
    assert len(matrix) == len(cases) * len(LIVE_ADAPTERS)
    for adapter in LIVE_ADAPTERS:
        runs = [r for r in matrix if r.adapter == adapter]
        assert len(runs) == len(cases)
        assert all(r.status != "unavailable" for r in runs), f"{adapter} binary missing"
        assert all(r.outcome in ("tree", "error") for r in runs), f"{adapter} timeout/adapter crash"
        assert all(not r.tool_version.startswith("unknown") for r in runs), f"{adapter} version unknown"
        assert all(r.status in ("pass", "divergence_must", "divergence_should", "observation") for r in runs)
    # Expected outcomes agree with the case metadata.
    for run in matrix:
        case = get_case(run.case_id)
        assert (run.expected_outcome == "error") == case.expect_error
    # Every MUST case has at least one conforming real tool.
    by_case: dict[str, list[CaseRun]] = {}
    for run in matrix:
        by_case.setdefault(run.case_id, []).append(run)
    for case in cases:
        if case.label == "MUST":
            assert any(r.status == "pass" for r in by_case[case.id]), case.id


def test_live_umoci_conforms_on_every_must_case(matrix: list[CaseRun]) -> None:
    umoci_runs = [r for r in matrix if r.adapter == "umoci" and r.label == "MUST"]
    assert len(umoci_runs) == 65
    bad = [(r.case_id, r.status, r.detail) for r in umoci_runs if r.status != "pass"]
    assert bad == [], f"umoci MUST divergences: {bad}"
    assert _one(matrix, "wh-file-readd-modified", "umoci").status == "pass"
    assert _one(matrix, "same-opq-spec-example-after", "umoci").status == "pass"
    assert _one(matrix, "opq-root", "umoci").status == "pass"


def test_live_crane_hides_same_layer_file_after_whiteout(matrix: list[CaseRun]) -> None:
    run = _one(matrix, "wh-file-readd-modified", "crane")
    assert run.status == "divergence_must"
    assert run.comparison is not None and run.comparison.missing == ["f"]
    # Same bug class: canonical whiteout-before-readd ordering only.
    for case_id in ("wh-file-to-dir", "wh-dir-to-file", "same-wh-then-symlink", "multi-symlink-dir-replaced"):
        r = _one(matrix, case_id, "crane")
        assert r.status == "divergence_must", (case_id, r.status, r.detail)
    # Reverse ordering and opaque-ordering cases pass, isolating the defect.
    assert _one(matrix, "same-file-then-wh", "crane").status == "pass"
    assert _one(matrix, "same-opq-spec-example-after", "crane").status == "pass"
    assert _one(matrix, "opq-root", "crane").status == "pass"
    assert _one(matrix, "wh-spec-example", "crane").status == "pass"


def test_live_syft_filters_valid_whiteouts_but_not_invalid_marker(matrix: list[CaseRun]) -> None:
    for case_id in ("wh-spec-example", "opq-basic", "same-opq-spec-example-after", "wh-file-readd-modified"):
        assert _one(matrix, case_id, "syft").status == "pass", case_id
    run = _one(matrix, "should-empty-wh-root", "syft")
    assert run.status == "divergence_should"
    assert run.outcome == "tree"
    assert run.observed is not None and ".wh." in run.observed


def test_live_docker_core_whiteout_semantics(matrix: list[CaseRun]) -> None:
    for case_id in (
        "wh-spec-example",
        "wh-file-to-dir",
        "same-opq-spec-example-after",
        "opq-basic",
        "multi-five-layers",
        "fmt-zstd-layer",
    ):
        r = _one(matrix, case_id, "docker")
        assert r.status == "pass", (case_id, r.status, r.detail)


def test_live_minimizer_reduces_crane_same_layer_bug(tool_dir: Path, tmp_path: Path) -> None:
    case = get_case("wh-file-readd-modified")
    result = minimize_case(
        case,
        get_adapter("crane"),
        tmp_path,
        timeout=30.0,
        tool_dir=tool_dir,
        max_runs=40,
    )
    assert result.status == "divergence_must"
    assert result.original_entries == 3 and result.minimized_entries == 2
    assert result.original_layers == 2 and result.minimized_layers == 1
    assert [e.path for layer in result.case.layers for e in layer.entries] == [".wh.f", "f"]
    assert set(result.expected_tree) == {"f"}
    assert result.observed_tree == {}
    assert not result.truncated
