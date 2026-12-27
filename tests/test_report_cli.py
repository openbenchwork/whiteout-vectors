"""Report rendering and CLI tests (offline, using a fake adapter where needed)."""

from __future__ import annotations

import csv
import hashlib
import json
import tarfile
from pathlib import Path

from whiteout_vectors import cli
from whiteout_vectors.adapters import ADAPTERS
from whiteout_vectors.adapters.base import Adapter, AdapterRun
from whiteout_vectors.cases import get_case
from whiteout_vectors.compare import TreeComparison
from whiteout_vectors.layout import PreparedCase
from whiteout_vectors.model import Capabilities, ObservedNode
from whiteout_vectors.oracle import expected_for_case
from whiteout_vectors.report import CSV_COLUMNS, build_summary, render_markdown, write_reports
from whiteout_vectors.runner import CaseRun


def _run(case_id: str, adapter: str, status: str, outcome: str = "tree", detail: str = "x") -> CaseRun:
    case = get_case(case_id)
    expected = expected_for_case(case)
    comp = None
    if status in ("divergence_must", "observation"):
        comp = TreeComparison(match=False, missing=["f"], unexpected=[])
    return CaseRun(
        case_id=case.id,
        title=case.title,
        label=case.label,
        clauses=case.clauses,
        adapter=adapter,
        tool_version=f"{adapter} 1.0",
        expected_outcome=expected.outcome,
        outcome=outcome,
        status=status,
        comparison=comp,
        detail=detail,
        returncode=1 if outcome == "error" else 0,
        expected=expected,
        observed={"f": ObservedNode(kind="file", sha256="0" * 64)} if comp else None,
    )


def test_report_outputs_are_deterministic_and_complete(tmp_path: Path) -> None:
    runs = [
        _run("wh-file-root", "alpha", "pass", detail="match"),
        _run("wh-file-readd-modified", "beta", "divergence_must", detail="missing=f"),
        _run("should-empty-wh-root", "beta", "divergence_should", detail="returned a tree instead of an error"),
        _run("edge-wh-nonexistent", "alpha", "observation", detail="unexpected=ghost"),
        _run("wh-file-root", "beta", "pass", detail="match"),
    ]
    minimized = [
        {
            "original_case_id": "wh-file-readd-modified",
            "adapter": "beta",
            "label": "MUST",
            "original_layer_count": 2,
            "minimized_layer_count": 1,
            "original_entry_count": 3,
            "minimized_entry_count": 2,
            "adapter_runs": 12,
            "status_after_minimization": "divergence_must",
            "detail": "missing=f",
        }
    ]
    out_a = tmp_path / "a"
    out_b = tmp_path / "b"
    summary_a = write_reports(runs, out_a, minimized=minimized)
    write_reports(runs, out_b, minimized=minimized)
    for name in ("summary.json", "results.csv", "report.md"):
        assert (out_a / name).read_bytes() == (out_b / name).read_bytes(), name

    summary = json.loads((out_a / "summary.json").read_text())
    assert summary == summary_a
    assert summary["spec"]["commit"] == "4feed4a6674e59d301b9294f187ac46acb2de99f"
    assert summary["corpus"]["total"] == 80
    assert summary["matrix"]["total_runs"] == 5
    assert summary["matrix"]["by_status"]["pass"] == 2
    assert len(summary["must_divergences"]) == 1
    assert summary["must_divergences"][0]["case_id"] == "wh-file-readd-modified"
    assert summary["must_divergences"][0]["adapters"][0]["expected_tree"]["f"] == {"kind": "file", "content": "new"}
    assert len(summary["should_divergences"]) == 1
    assert len(summary["observations"]) == 1
    assert summary["minimized"][0]["adapter_runs"] == 12
    assert [a["name"] for a in summary["adapters"]] == ["alpha", "beta"]
    assert summary["adapters"][0]["counts"]["pass"] == 1
    assert summary["adapters"][0]["counts"]["observation"] == 1

    with open(out_a / "results.csv", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert rows[0].keys() == set(CSV_COLUMNS)
    assert len(rows) == 5
    assert rows[1]["case_id"] == "wh-file-readd-modified" and rows[1]["missing"] == "f"

    md = (out_a / "report.md").read_text()
    for heading in (
        "# whiteout-vectors live report",
        "## MUST divergences",
        "## SHOULD divergences",
        "## Unspecified observations",
        "## Minimized divergent fixtures",
        "## Full matrix",
    ):
        assert heading in md
    assert "`wh-file-readd-modified`" in md
    assert "2→1" in md and "3→2" in md
    assert render_markdown(build_summary(runs)) == render_markdown(build_summary(runs))


def test_cli_list_show_generate_and_bundle(tmp_path: Path, capsys) -> None:
    assert cli.main(["list", "--label", "SHOULD"]) == 0
    out = capsys.readouterr().out
    assert "should-empty-wh-root" in out and "5 case(s) shown." in out

    assert cli.main(["list", "--json", "--tag", "spec-example"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert {c["id"] for c in data} >= {"wh-spec-example", "same-opq-spec-example-after"}

    assert cli.main(["show", "same-opq-spec-example-after", "--json"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["label"] == "MUST"
    assert shown["layers"][1]["entries"][-1]["path"] == "a/.wh..wh..opq"
    assert shown["expected_tree"]["a/b/c/foo"] == {"kind": "file", "content": "foo"}

    gen_dir = tmp_path / "gen"
    assert cli.main(["generate", str(gen_dir), "--case", "wh-file-root", "--case", "opq-basic"]) == 0
    assert "Wrote 2 case(s)" in capsys.readouterr().out
    assert (gen_dir / "wh-file-root" / "layout" / "index.json").is_file()
    meta = json.loads((gen_dir / "opq-basic" / "case.json").read_text())
    assert meta["expected_tree"]["bin"] == {"kind": "dir"}
    assert meta["manifest_digest"].startswith("sha256:")
    expected_tree = json.loads((gen_dir / "wh-file-root" / "expected-tree.json").read_text())
    assert set(expected_tree) == {"keep"}

    bundle = tmp_path / "bundle.tar.gz"
    assert cli.main(["bundle", str(bundle), "--case", "wh-file-root"]) == 0
    captured = capsys.readouterr().out
    assert "Wrote bundle" in captured
    with tarfile.open(bundle, mode="r:gz") as tf:
        names = tf.getnames()
    assert "whiteout-vectors/cases/wh-file-root/layout/index.json" in names
    assert "whiteout-vectors/index.json" in names


class _FakeCliAdapter(Adapter):
    name = "fake"
    capabilities = Capabilities()

    def binary_name(self) -> str:
        return "fake"

    def binary(self, tool_dir=None) -> Path:
        return Path("/bin/true")

    def _detect_version(self, binary: Path) -> str:
        return "fake 1"

    def run(self, prepared: PreparedCase, timeout: float, tool_dir=None) -> AdapterRun:
        if prepared.case.expect_error:
            return AdapterRun("fake", "fake 1", "tree", tree={})
        tree: dict[str, ObservedNode] = {}
        for path, node in prepared.expected.tree.items():
            sha = None
            if node.kind == "file":
                sha = hashlib.sha256((node.content or "").encode()).hexdigest()
            tree[path] = ObservedNode(kind=node.kind, sha256=sha, linkname=node.linkname)
        # Drop root-level "f" to simulate the same-layer whiteout bug.
        if "f" in tree:
            tree.pop("f")
        return AdapterRun("fake", "fake 1", "tree", tree=tree)


def test_cli_run_and_minimize_with_registered_fake_adapter(tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.setitem(ADAPTERS, "fake", _FakeCliAdapter())
    out_dir = tmp_path / "reports"
    rc = cli.main(
        [
            "run",
            "--adapters",
            "fake",
            "--case",
            "wh-file-readd-modified",
            "--case",
            "wh-file-root",
            "--out-dir",
            str(out_dir),
            "--minimize",
            "--quiet",
        ]
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert "Run complete" in captured.out
    summary = json.loads((out_dir / "summary.json").read_text())
    # wh-file-readd-modified drops f -> must divergence; wh-file-root has no f -> pass.
    statuses = {item["id"]: item["results"]["fake"]["status"] for item in summary["cases"]}
    assert statuses["wh-file-readd-modified"] == "divergence_must"
    assert statuses["wh-file-root"] == "pass"
    assert len(summary["minimized"]) == 1
    min_file = out_dir / "minimized" / "wh-file-readd-modified--fake.json"
    assert min_file.is_file()
    payload = json.loads(min_file.read_text())
    assert payload["minimized_entry_count"] <= payload["original_entry_count"]
    assert (out_dir / "report.md").is_file() and (out_dir / "results.csv").is_file()

    min_out = tmp_path / "minout"
    rc = cli.main(
        [
            "minimize",
            "wh-file-readd-modified",
            "--adapter",
            "fake",
            "--out",
            str(min_out),
        ]
    )
    assert rc == 0
    capsys.readouterr()
    assert (min_out / "layout" / "index.json").is_file()
    assert (min_out / "minimized.json").is_file()
    min_meta = json.loads((min_out / "case.json").read_text())
    assert min_meta["id"].endswith("--minimized")


def test_cli_minimize_reports_non_divergent_case(tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.setitem(ADAPTERS, "fake", _FakeCliAdapter())
    rc = cli.main(["minimize", "wh-file-root", "--adapter", "fake"])
    assert rc == 1
    assert "No divergence" in capsys.readouterr().out
