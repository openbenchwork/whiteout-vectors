"""Deterministic JSON/CSV/Markdown report generation."""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

from .adapters import ADAPTERS, DEFAULT_ADAPTER_ORDER
from .cases import get_case, get_cases
from .model import ObservedNode
from .oracle import expected_for_case, tree_to_jsonable
from .runner import STATUS_ORDER, CaseRun
from .spec import (
    CLAUSES,
    LABEL_DEFINITIONS,
    SPEC_BLOB_URL,
    SPEC_COMMIT,
    SPEC_COMMIT_DATE,
    SPEC_LAYER_SHA256,
    SPEC_SNAPSHOT_DATE,
)

CSV_COLUMNS = [
    "case_id",
    "title",
    "label",
    "clauses",
    "adapter",
    "tool_version",
    "expected_outcome",
    "outcome",
    "status",
    "detail",
    "returncode",
    "missing",
    "unexpected",
    "kind_mismatch",
    "content_mismatch",
    "link_mismatch",
    "path_only_compare",
]

STATUS_GLYPH = {
    "pass": "ok",
    "divergence_must": "FAIL",
    "divergence_should": "SHOULD",
    "observation": "obs",
    "unavailable": "n/a",
}


def _observed_json(observed: dict[str, ObservedNode] | None) -> dict[str, object] | None:
    if observed is None:
        return None
    out: dict[str, object] = {}
    for path in sorted(observed):
        node = observed[path]
        out[path] = {"kind": node.kind, "sha256": node.sha256, "linkname": node.linkname}
    return out


def _ordered_adapters(runs: list[CaseRun]) -> list[str]:
    seen: list[str] = []
    for run in runs:
        if run.adapter not in seen:
            seen.append(run.adapter)
    return sorted(seen, key=lambda n: DEFAULT_ADAPTER_ORDER.index(n) if n in DEFAULT_ADAPTER_ORDER else 99)


def build_summary(
    runs: list[CaseRun],
    *,
    minimized: list[dict[str, object]] | None = None,
    generated_by: str = "experiments/run_live.py",
) -> dict[str, object]:
    """Build a deterministic summary document from run results."""
    cases = get_cases()
    adapters = _ordered_adapters(runs)
    by_case: dict[str, dict[str, CaseRun]] = {}
    for run in runs:
        by_case.setdefault(run.case_id, {})[run.adapter] = run

    labels = Counter(case.label for case in cases)
    tags = Counter(tag for case in cases for tag in case.tags)
    corpus = {
        "total": len(cases),
        "by_label": {label: labels.get(label, 0) for label in ("MUST", "SHOULD", "unspecified")},
        "by_tag": dict(sorted(tags.items())),
    }

    adapter_entries: list[dict[str, object]] = []
    for name in adapters:
        adapter_runs = [r for r in runs if r.adapter == name]
        adapter_obj = ADAPTERS.get(name)
        counts = {status: 0 for status in STATUS_ORDER}
        for r in adapter_runs:
            counts[r.status] = counts.get(r.status, 0) + 1
        adapter_entries.append(
            {
                "name": name,
                "tool_version": adapter_runs[0].tool_version if adapter_runs else "unavailable",
                "capabilities": adapter_obj.capabilities.as_dict() if adapter_obj else {},
                "transport_note": adapter_obj.transport_note if adapter_obj else "",
                "cases_run": len(adapter_runs),
                "counts": counts,
            }
        )

    total_by_status = Counter(r.status for r in runs)

    def collect(status: str) -> list[dict[str, object]]:
        grouped: dict[str, list[CaseRun]] = {}
        for run in runs:
            if run.status == status:
                grouped.setdefault(run.case_id, []).append(run)
        out: list[dict[str, object]] = []
        order = {case.id: i for i, case in enumerate(cases)}
        for case_id in sorted(grouped, key=lambda cid: order.get(cid, 9999)):
            case = get_case(case_id)
            expected = expected_for_case(case)
            entries: list[dict[str, object]] = []
            for run in grouped[case_id]:
                entry: dict[str, object] = {
                    "adapter": run.adapter,
                    "tool_version": run.tool_version,
                    "outcome": run.outcome,
                    "returncode": run.returncode,
                    "detail": run.detail,
                    "comparison": run.comparison.as_dict() if run.comparison else None,
                }
                if status in ("divergence_must", "observation"):
                    entry["expected_tree"] = tree_to_jsonable(expected.tree) if expected.outcome == "tree" else None
                    entry["observed_tree"] = _observed_json(run.observed)
                entries.append(entry)
            out.append(
                {
                    "case_id": case_id,
                    "title": case.title,
                    "label": case.label,
                    "clauses": list(case.clauses),
                    "clause_refs": [CLAUSES[c]["ref"] for c in case.clauses],
                    "rationale": case.rationale,
                    "expected_outcome": expected.outcome,
                    "expected_tree": tree_to_jsonable(expected.tree) if expected.outcome == "tree" else None,
                    "adapters": entries,
                }
            )
        return out

    case_matrix: list[dict[str, object]] = []
    run_case_ids = {r.case_id for r in runs}
    for case in cases:
        if case.id not in run_case_ids:
            continue
        results: dict[str, object] = {}
        for name in adapters:
            run = by_case.get(case.id, {}).get(name)
            if run is not None:
                results[name] = {"status": run.status, "detail": run.detail}
        expected = expected_for_case(case)
        case_matrix.append(
            {
                "id": case.id,
                "label": case.label,
                "clauses": list(case.clauses),
                "expected_outcome": expected.outcome,
                "results": results,
            }
        )

    summary: dict[str, object] = {
        "schema": "whiteout-vectors-summary/1",
        "generated_by": generated_by,
        "spec": {
            "repository": "opencontainers/image-spec",
            "commit": SPEC_COMMIT,
            "commit_date": SPEC_COMMIT_DATE,
            "snapshot_date": SPEC_SNAPSHOT_DATE,
            "layer_md_sha256": SPEC_LAYER_SHA256,
            "url": SPEC_BLOB_URL,
        },
        "label_definitions": LABEL_DEFINITIONS,
        "corpus": corpus,
        "adapters": adapter_entries,
        "matrix": {
            "total_runs": len(runs),
            "by_status": {
                status: total_by_status.get(status, 0) for status in STATUS_ORDER if total_by_status.get(status, 0)
            },
        },
        "must_divergences": collect("divergence_must"),
        "should_divergences": collect("divergence_should"),
        "observations": collect("observation"),
        "minimized": minimized or [],
        "cases": case_matrix,
    }
    return summary


def write_csv(runs: list[CaseRun], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for run in runs:
            row = run.to_row()
            writer.writerow({key: row.get(key, "") for key in CSV_COLUMNS})


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(summary: dict[str, object]) -> str:
    """Render a human-readable Markdown report from a summary document."""
    corpus = summary["corpus"]
    spec = summary["spec"]
    adapters = summary["adapters"]
    lines: list[str] = []
    lines.append("# whiteout-vectors live report")
    lines.append("")
    lines.append(
        f"Generated by `{summary['generated_by']}` from the checked-in vector corpus and "
        "real external tools. This file is regenerated by code; do not hand-edit numbers."
    )
    lines.append("")
    lines.append("## Specification snapshot")
    lines.append("")
    lines.append(
        f"- Source: `opencontainers/image-spec` `layer.md` at commit `{spec['commit']}` ({spec['commit_date']})."
    )
    lines.append(f"- Snapshot date: {spec['snapshot_date']}; raw `layer.md` SHA-256: `{spec['layer_md_sha256']}`.")
    lines.append(f"- URL: {spec['url']}")
    lines.append(
        f"- Corpus: **{corpus['total']} cases** — " + ", ".join(f"{k} {v}" for k, v in corpus["by_label"].items()) + "."
    )
    lines.append("")
    lines.append("### Label rubric")
    lines.append("")
    for label, definition in summary["label_definitions"].items():
        lines.append(f"- **{label}**: {definition}")
    lines.append("")
    lines.append("## Adapters and status counts")
    lines.append("")
    header = "| Adapter | Tool version | Capabilities | " + " | ".join(STATUS_ORDER) + " |"
    lines.append(header)
    lines.append("|---|---|---|" + "---|" * len(STATUS_ORDER))
    for adapter in adapters:
        caps = adapter["capabilities"]
        cap_text = ",".join(k for k, v in caps.items() if v) or "paths-only"
        counts = adapter["counts"]
        lines.append(
            f"| {adapter['name']} | {_md_escape(str(adapter['tool_version']))} | {cap_text} | "
            + " | ".join(str(counts.get(status, 0)) for status in STATUS_ORDER)
            + " |"
        )
    lines.append("")
    lines.append("Transport / normalization per adapter:")
    lines.append("")
    for adapter in adapters:
        lines.append(f"- **{adapter['name']}**: {adapter['transport_note']}")
    lines.append("")
    matrix = summary["matrix"]
    lines.append(
        f"Total adapter runs: **{matrix['total_runs']}** ("
        + ", ".join(f"{k}: {v}" for k, v in matrix["by_status"].items())
        + ")."
    )
    lines.append("")

    lines.append("## MUST divergences")
    lines.append("")
    if not summary["must_divergences"]:
        lines.append("No MUST-level divergences were observed.")
        lines.append("")
    else:
        lines.append("| Case | Adapter | Detail |")
        lines.append("|---|---|---|")
        for item in summary["must_divergences"]:
            for entry in item["adapters"]:
                lines.append(f"| `{item['case_id']}` | {entry['adapter']} | {_md_escape(str(entry['detail']))} |")
        lines.append("")
        lines.append("### Expected vs observed trees for MUST divergences")
        lines.append("")
        for item in summary["must_divergences"]:
            lines.append(f"#### `{item['case_id']}` — {item['title']}")
            lines.append("")
            lines.append(f"- Label: {item['label']}; clauses: {', '.join(item['clause_refs'])}")
            lines.append(f"- Rationale: {item['rationale']}")
            exp_tree = item.get("expected_tree") or {}
            exp_text = (
                ", ".join(
                    f"`{p}`"
                    + ("/" if n["kind"] == "dir" else (" -> " + str(n["linkname"]) if n["kind"] == "symlink" else ""))
                    for p, n in exp_tree.items()
                )
                or "(empty)"
            )
            lines.append(f"- Expected tree: {exp_text}")
            for entry in item["adapters"]:
                lines.append(f"- **{entry['adapter']}**: {entry['detail']}")
                obs = entry.get("observed_tree") or {}
                obs_text = (
                    ", ".join(
                        f"`{p}`"
                        + (
                            "/"
                            if n["kind"] == "dir"
                            else (" -> " + str(n["linkname"]) if n["kind"] == "symlink" else "")
                        )
                        for p, n in obs.items()
                    )
                    or "(empty)"
                )
                lines.append(f"  - Observed tree: {obs_text}")
            lines.append("")

    lines.append("## SHOULD divergences")
    lines.append("")
    if not summary["should_divergences"]:
        lines.append("No SHOULD-level divergences were observed.")
    else:
        lines.append("| Case | Adapter | Detail |")
        lines.append("|---|---|---|")
        for item in summary["should_divergences"]:
            for entry in item["adapters"]:
                lines.append(f"| `{item['case_id']}` | {entry['adapter']} | {_md_escape(str(entry['detail']))} |")
    lines.append("")

    lines.append("## Unspecified observations")
    lines.append("")
    if not summary["observations"]:
        lines.append("No differences on unspecified cases were observed.")
    else:
        lines.append("| Case | Adapter | Detail |")
        lines.append("|---|---|---|")
        for item in summary["observations"]:
            for entry in item["adapters"]:
                lines.append(f"| `{item['case_id']}` | {entry['adapter']} | {_md_escape(str(entry['detail']))} |")
    lines.append("")

    lines.append("## Minimized divergent fixtures")
    lines.append("")
    if not summary.get("minimized"):
        lines.append("No minimized fixtures were generated in this run.")
    else:
        lines.append("| Original case | Adapter | Label | Layers | Entries | Tool runs | Status | Detail |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for item in summary["minimized"]:
            lines.append(
                f"| `{item['original_case_id']}` | {item['adapter']} | {item['label']} | "
                f"{item['original_layer_count']}→{item['minimized_layer_count']} | "
                f"{item['original_entry_count']}→{item['minimized_entry_count']} | "
                f"{item['adapter_runs']} | {item['status_after_minimization']} | "
                f"{_md_escape(str(item['detail']))} |"
            )
        lines.append("")
        lines.append("Full minimized case specs and observed trees are checked in under `reports/minimized/`.")
    lines.append("")

    lines.append("## Full matrix")
    lines.append("")
    adapter_names = [a["name"] for a in adapters]
    lines.append("| Case | Label | " + " | ".join(adapter_names) + " |")
    lines.append("|---|---|" + "---|" * len(adapter_names))
    for item in summary["cases"]:
        cells = []
        for name in adapter_names:
            res = item["results"].get(name)
            cells.append(STATUS_GLYPH.get(res["status"], "?") if res else "-")
        lines.append(f"| `{item['id']}` | {item['label']} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append(
        "Legend: `ok` = matches oracle; `FAIL` = MUST divergence; `SHOULD` = SHOULD non-compliance; "
        "`obs` = difference on an unspecified case; `n/a` = adapter binary unavailable."
    )
    lines.append("")
    lines.append("## Scope and limitations")
    lines.append("")
    lines.append(
        "- Only whiteout, deletion, ordering, and multi-layer overlay semantics are in scope. Hardlinks, devices, "
        "xattrs, sparse files, UID/GID/mtime, security escapes (e.g. `.wh...`/`..` names), and signature "
        "verification are not tested."
    )
    lines.append(
        "- Case labels describe the pinned `layer.md` snapshot; `unspecified` divergences are interoperability "
        "observations, not specification violations."
    )
    lines.append(
        "- Tool behavior is environment-specific (Docker storage driver/version, rootless vs root unpack, "
        "adapter transport). See the version column and `reports/findings.md` for exact scope."
    )
    lines.append("")
    return "\n".join(lines)


def write_reports(
    runs: list[CaseRun],
    out_dir: Path,
    *,
    minimized: list[dict[str, object]] | None = None,
    generated_by: str = "experiments/run_live.py",
) -> dict[str, object]:
    """Write summary.json, results.csv, and report.md into ``out_dir``."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = build_summary(runs, minimized=minimized, generated_by=generated_by)
    (out_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    write_csv(runs, out_dir / "results.csv")
    (out_dir / "report.md").write_text(render_markdown(summary) + "\n", encoding="utf-8")
    return summary
