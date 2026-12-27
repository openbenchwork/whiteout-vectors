#!/usr/bin/env python3
"""Run the full vector corpus against real adapters and regenerate reports/.

Typical use (after experiments/fetch_tools.sh):

    uv run python experiments/run_live.py --tool-dir .runtime/tools --out-dir reports

Outputs (deterministic for a fixed tool set and environment):
    reports/summary.json, reports/results.csv, reports/report.md,
    reports/minimized/<case>--<adapter>.json
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from whiteout_vectors.adapters import get_adapter, resolve_adapter_names  # noqa: E402
from whiteout_vectors.cli import minimize_failures  # noqa: E402
from whiteout_vectors.report import write_reports  # noqa: E402
from whiteout_vectors.runner import run_matrix  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool-dir", type=Path, default=ROOT / ".runtime" / "tools")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "reports")
    parser.add_argument("--adapters", nargs="+", default=["all"])
    parser.add_argument("--case", action="append", default=None)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--no-minimize", action="store_true")
    parser.add_argument("--minimize-observations", action="store_true")
    parser.add_argument("--minimize-max-runs", type=int, default=80)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    names = resolve_adapter_names(args.adapters)
    for name in names:
        adapter = get_adapter(name)
        if not adapter.available(args.tool_dir):
            print(f"error: required adapter {name!r} unavailable in {args.tool_dir}", file=sys.stderr)
            return 2

    def progress(run):
        if run.status != "pass":
            print(
                f"{run.case_id:38s} {run.adapter:7s} {run.status:18s} {run.detail[:170]}",
                file=sys.stderr,
                flush=True,
            )

    runs = run_matrix(
        names,
        args.case,
        timeout=args.timeout,
        tool_dir=args.tool_dir,
        progress=None if args.quiet else progress,
    )
    print(f"Ran {len(runs)} adapter runs.")
    minimized: list[dict[str, object]] = []
    if not args.no_minimize:
        minimized = minimize_failures(
            runs,
            tool_dir=args.tool_dir,
            timeout=min(args.timeout, 45.0),
            out_dir=args.out_dir,
            include_observations=args.minimize_observations,
            max_runs=args.minimize_max_runs,
        )
        print(f"Minimized {len(minimized)} divergent case/adapter pairs.")
    summary = write_reports(
        runs,
        args.out_dir,
        minimized=minimized,
        generated_by="experiments/run_live.py",
    )
    print("Status totals:", summary["matrix"]["by_status"])
    for adapter in summary["adapters"]:
        print(f"  {adapter['name']:7s} {adapter['tool_version']}: {adapter['counts']}")
    print(f"Wrote reports to {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
