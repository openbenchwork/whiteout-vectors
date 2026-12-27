"""Command-line interface for whiteout-vectors."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

from . import __version__
from .adapters import ADAPTERS, DEFAULT_ADAPTER_ORDER, get_adapter, resolve_adapter_names
from .cases import get_case, get_cases
from .layout import canonical_json, case_metadata, export_bundle, write_layout
from .minimize import minimize_case
from .model import Case
from .oracle import expected_for_case, format_tree, tree_to_jsonable
from .report import write_reports
from .runner import DIVERGENCE_STATUSES, FAILURE_STATUSES, CaseRun, run_matrix, run_single
from .spec import CLAUSES


def _case_json(case: Case) -> dict[str, object]:
    expected = expected_for_case(case)
    return case_metadata(case, expected)


def _cmd_list(args: argparse.Namespace) -> int:
    cases = get_cases()
    if args.label:
        cases = [c for c in cases if c.label == args.label]
    if args.tag:
        cases = [c for c in cases if args.tag in c.tags]
    if args.json:
        print(json.dumps([_case_json(c) for c in cases], indent=2, sort_keys=True, ensure_ascii=False))
        return 0
    for case in cases:
        print(f"{case.id:38s} {case.label:11s} {','.join(case.clauses):28s} {case.title}")
    print(f"\n{len(cases)} case(s) shown.")
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    case = get_case(args.case_id)
    expected = expected_for_case(case)
    if args.json:
        print(json.dumps(_case_json(case), indent=2, sort_keys=True, ensure_ascii=False))
        return 0
    print(f"{case.id}: {case.title}")
    print(f"Label: {case.label}    Tags: {', '.join(case.tags) or '-'}")
    print(f"Rationale: {case.rationale}")
    for clause in case.clauses:
        info = CLAUSES[clause]
        print(f"Clause [{clause}] {info['ref']}: {info['quote']}")
    for index, layer in enumerate(case.layers):
        print(f"Layer {index} ({layer.compression}):")
        if not layer.entries:
            print("  (empty)")
        for entry in layer.entries:
            if entry.kind == "dir":
                print(f"  {entry.path}/  (dir)")
            elif entry.kind == "symlink":
                print(f"  {entry.path} -> {entry.linkname}")
            else:
                suffix = "" if entry.content == "" else f" = {entry.content!r}"
                print(f"  {entry.path}{suffix}")
    print("Expected outcome:", expected.outcome)
    if expected.outcome == "error":
        print("Expected error:", expected.error)
    else:
        print("Expected tree:")
        for line in format_tree(expected.tree).splitlines():
            print("  " + line)
    return 0


def _cmd_generate(args: argparse.Namespace) -> int:
    cases = [get_case(cid) for cid in args.case] if args.case else get_cases()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for case in cases:
        case_dir = out_dir / case.id
        case_dir.mkdir(parents=True, exist_ok=True)
        layout = write_layout(case, case_dir / "layout")
        meta = _case_json(case)
        meta["manifest_digest"] = layout.manifest_digest
        meta["layer_digests"] = list(layout.layer_digests)
        (case_dir / "case.json").write_bytes(canonical_json(meta) + b"\n")
        expected = expected_for_case(case)
        (case_dir / "expected-tree.json").write_bytes(canonical_json(tree_to_jsonable(expected.tree)) + b"\n")
    print(f"Wrote {len(cases)} case(s) to {out_dir} as OCI image layouts (tag: latest).")
    return 0


def _cmd_bundle(args: argparse.Namespace) -> int:
    cases = [get_case(cid) for cid in args.case] if args.case else get_cases()
    info = export_bundle(cases, Path(args.out), version=args.version or __version__)
    print(json.dumps(info, sort_keys=True))
    print(f"Wrote bundle to {args.out}")
    return 0


def _print_run_line(run: CaseRun) -> None:
    if run.status == "pass":
        return
    print(f"  {run.case_id:38s} {run.adapter:7s} {run.status:18s} {run.detail[:160]}", file=sys.stderr)


def minimize_failures(
    runs: list[CaseRun],
    *,
    tool_dir: Path | None,
    timeout: float,
    out_dir: Path,
    include_observations: bool,
    max_runs: int,
) -> list[dict[str, object]]:
    wanted = set(FAILURE_STATUSES) | ({"observation"} if include_observations else set())
    min_dir = out_dir / "minimized"
    if min_dir.exists():
        shutil.rmtree(min_dir)
    min_dir.mkdir(parents=True, exist_ok=True)
    summaries: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory(prefix="whiteout-minimize-") as tmp:
        work_root = Path(tmp)
        for run in runs:
            if run.status not in wanted:
                continue
            case = get_case(run.case_id)
            adapter = get_adapter(run.adapter)
            try:
                result = minimize_case(
                    case,
                    adapter,
                    work_root,
                    timeout=timeout,
                    tool_dir=tool_dir,
                    max_runs=max_runs,
                    initial=run,
                )
            except ValueError as exc:
                print(f"  minimize skipped for {run.case_id}/{run.adapter}: {exc}", file=sys.stderr)
                continue
            payload = result.to_jsonable()
            filename = f"{run.case_id}--{run.adapter}.json"
            (min_dir / filename).write_text(
                json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            summaries.append(
                {
                    "original_case_id": result.case_id,
                    "adapter": result.adapter,
                    "tool_version": result.tool_version,
                    "label": result.label,
                    "original_layer_count": result.original_layers,
                    "minimized_layer_count": result.minimized_layers,
                    "original_entry_count": result.original_entries,
                    "minimized_entry_count": result.minimized_entries,
                    "adapter_runs": result.runs,
                    "truncated": result.truncated,
                    "status_after_minimization": result.status,
                    "detail": result.detail,
                    "file": f"minimized/{filename}",
                }
            )
            print(
                f"  minimized {run.case_id}/{run.adapter}: "
                f"{result.original_entries}->{result.minimized_entries} entries, "
                f"{result.original_layers}->{result.minimized_layers} layers, {result.runs} runs",
                file=sys.stderr,
            )
    return summaries


def _cmd_run(args: argparse.Namespace) -> int:
    names = resolve_adapter_names(args.adapters)
    for name in names:
        adapter = get_adapter(name)
        if not adapter.available(args.tool_dir):
            print(
                f"warning: adapter {name!r} unavailable: binary {adapter.binary_name()!r} not found",
                file=sys.stderr,
            )
    work_root = Path(args.work_dir) if args.work_dir else None
    if args.out_dir:
        Path(args.out_dir).mkdir(parents=True, exist_ok=True)
    runs = run_matrix(
        names,
        args.case,
        timeout=args.timeout,
        tool_dir=args.tool_dir,
        work_root=work_root,
        keep_work=args.keep_work,
        progress=None if args.quiet else _print_run_line,
    )
    counts: dict[str, int] = {}
    for run in runs:
        counts[run.status] = counts.get(run.status, 0) + 1
    print("Run complete:", len(runs), "adapter runs;", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if args.out_dir:
        out_dir = Path(args.out_dir)
        minimized: list[dict[str, object]] = []
        if args.minimize or args.minimize_observations:
            minimized = minimize_failures(
                runs,
                tool_dir=args.tool_dir,
                timeout=args.timeout,
                out_dir=out_dir,
                include_observations=args.minimize_observations,
                max_runs=args.minimize_max_runs,
            )
        else:
            # Preserve existing minimized files listed in out_dir/minimized when regenerating
            # reports without re-running the minimizer?  No: only report what this run did.
            minimized = []
        write_reports(runs, out_dir, minimized=minimized, generated_by="whiteout-vectors run")
        print(f"Wrote {out_dir / 'summary.json'}, {out_dir / 'results.csv'}, {out_dir / 'report.md'}")
    return 0


def _cmd_minimize(args: argparse.Namespace) -> int:
    case = get_case(args.case_id)
    adapter = get_adapter(args.adapter)
    if not adapter.available(args.tool_dir):
        print(f"error: adapter {adapter.name!r} binary not found", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="whiteout-minimize-") as tmp:
        tmp_path = Path(tmp)
        work = tmp_path / "initial"
        work.mkdir()
        initial = run_single(case, adapter, work, timeout=args.timeout, tool_dir=args.tool_dir)
        if initial.status not in DIVERGENCE_STATUSES:
            print(f"No divergence for {case.id} with {adapter.name} (status={initial.status}).")
            return 1
        result = minimize_case(
            case,
            adapter,
            tmp_path / "search",
            timeout=args.timeout,
            tool_dir=args.tool_dir,
            max_runs=args.max_runs,
            initial=initial,
        )
        payload = result.to_jsonable()
        if args.out:
            out_dir = Path(args.out)
            out_dir.mkdir(parents=True, exist_ok=True)
            write_layout(result.case, out_dir / "layout")
            meta = _case_json(result.case)
            (out_dir / "case.json").write_text(
                json.dumps(meta, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            (out_dir / "minimized.json").write_text(
                json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
            )
        print(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="whiteout-vectors",
        description="Deterministic OCI layer-unpacking test vectors for whiteout semantics.",
    )
    parser.add_argument("--version", action="version", version=f"whiteout-vectors {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="list vector cases")
    p_list.add_argument("--label", choices=["MUST", "SHOULD", "unspecified"])
    p_list.add_argument("--tag")
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=_cmd_list)

    p_show = sub.add_parser("show", help="show one case, its clauses, and expected tree")
    p_show.add_argument("case_id")
    p_show.add_argument("--json", action="store_true")
    p_show.set_defaults(func=_cmd_show)

    p_gen = sub.add_parser("generate", help="write OCI layouts for cases")
    p_gen.add_argument("out_dir")
    p_gen.add_argument("--case", action="append", help="case id (repeatable; default all)")
    p_gen.set_defaults(func=_cmd_generate)

    p_bundle = sub.add_parser("bundle", help="export release tarball of all cases")
    p_bundle.add_argument("out")
    p_bundle.add_argument("--case", action="append")
    p_bundle.add_argument("--version")
    p_bundle.set_defaults(func=_cmd_bundle)

    p_run = sub.add_parser("run", help="run cases against real tool adapters")
    p_run.add_argument(
        "--adapters", nargs="+", default=["all"], help=f"subset of {', '.join(DEFAULT_ADAPTER_ORDER)} or all"
    )
    p_run.add_argument("--case", action="append")
    p_run.add_argument("--timeout", type=float, default=60.0)
    p_run.add_argument("--tool-dir", type=Path, default=None, help="directory holding pinned tool binaries")
    p_run.add_argument("--out-dir", type=Path, default=None, help="write summary.json/results.csv/report.md here")
    p_run.add_argument("--minimize", action="store_true", help="minimize MUST/SHOULD divergent fixtures")
    p_run.add_argument("--minimize-observations", action="store_true", help="also minimize unspecified observations")
    p_run.add_argument("--minimize-max-runs", type=int, default=80)
    p_run.add_argument("--work-dir", type=Path, default=None)
    p_run.add_argument("--keep-work", action="store_true")
    p_run.add_argument("--quiet", action="store_true")
    p_run.set_defaults(func=_cmd_run)

    p_min = sub.add_parser("minimize", help="minimize a divergent case/adapter pair")
    p_min.add_argument("case_id")
    p_min.add_argument("--adapter", required=True, choices=list(ADAPTERS))
    p_min.add_argument("--timeout", type=float, default=45.0)
    p_min.add_argument("--tool-dir", type=Path, default=None)
    p_min.add_argument("--max-runs", type=int, default=80)
    p_min.add_argument("--out", type=Path, default=None, help="write minimized layout/case.json/minimized.json")
    p_min.set_defaults(func=_cmd_minimize)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
