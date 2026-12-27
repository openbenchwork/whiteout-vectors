# AGENTS.md — whiteout-vectors

Project-local instructions for agents working in this repository. Workspace-level rules
live in `~/workspaces/AGENTS.md` and machine rules in `~/.config/opencode/AGENTS.md`.

## What this repo is

Public Apache-2.0 Python CLI/package (`openbenchwork/whiteout-vectors`) providing
deterministic OCI layer-unpacking test vectors for whiteout semantics, an expected-tree
oracle derived from a pinned OCI image-spec `layer.md` snapshot, real-tool adapters
(umoci, Docker Engine, crane, Syft), a failure-preserving minimizer, and generated reports.

## Commands

```bash
uv sync --locked                       # install locked env (Python 3.12)
uv run ruff check .                    # lint (120 cols; ruff format for formatting)
uv run pytest                          # offline unit tests only (-m 'not live' in addopts)
bash experiments/fetch_tools.sh .runtime/tools   # pinned umoci 0.6.0, crane 0.22.1, syft 1.58.0 (SHA-256 verified)
uv run pytest -m live                  # live full matrix + minimizer (needs tools + Docker daemon)
uv run whiteout-vectors list|show|generate|bundle|run|minimize ...
uv run python experiments/run_live.py --tool-dir .runtime/tools --out-dir reports
uv run python experiments/check_crane_versions.py --out reports/crane-version-matrix.json
uv build                               # wheel + sdist
```

## Layout

- `src/whiteout_vectors/` — package (`spec.py`, `model.py`, `oracle.py`, `cases.py`,
  `layout.py`, `compare.py`, `runner.py`, `minimize.py`, `report.py`, `cli.py`,
  `adapters/`).
- `tests/` — offline unit tests; `test_live_tools.py` is marked `live`.
- `experiments/` — scripts that fetch pinned tools and regenerate checked-in evidence.
- `reports/` — generated evidence (`summary.json`, `results.csv`, `report.md`,
  `minimized/*.json`, `crane-version-matrix.json`) plus hand-written narrative
  `findings.md`.
- `docs/methodology.md` — exact oracle rules, label rubric, adapter normalization,
  minimizer invariants, scope, prior art.

## Rules and gotchas

- **Never hand-edit generated report numbers.** Change code in `src/`/`experiments/` and
  regenerate with `experiments/run_live.py`; keep `reports/findings.md` prose consistent
  with the generated `summary.json`.
- **Spec snapshot is pinned** in `src/whiteout_vectors/spec.py`
  (`4feed4a6674e59d301b9294f187ac46acb2de99f`). Quote clauses verbatim; line numbers refer
  to that file. If updating the snapshot, re-check every `clauses` mapping and label.
- **Labels are a rubric, not a scoreboard.** `MUST` requires an explicit MUST clause,
  definition, or worked example; `SHOULD` only the `.wh.` empty-basename sentence;
  everything ambiguous is `unspecified`. Do not relabel a case just because a tool fails it.
- **Cases must keep explicit parent directory tar entries** (validator enforces it except
  for `implicit-dir` / `security` tagged edge cases). The oracle synthesizes implicit parent
  dirs, while tar-replay tools (crane) do not emit directory headers they never saw; missing
  headers create false divergences.
- **Oracle semantics:** per layer, opaque markers apply first to lower tree, explicit
  whiteouts next to lower tree only, then same-layer additions in tar order. Whiteout
  markers never enter the tree. Invalid `.wh.` yields outcome `error` (SHOULD cases only).
- **Minimizer invariants** (`minimize.py`): preserve failure mode (error stays error, tree
  mismatch stays tree mismatch, SHOULD case keeps an invalid marker and returns a tree) and
  require structurally explicit directory headers. Removing either guard previously
  produced misleading minimized fixtures.
- **Adapters:** low-priority subprocesses (`os.nice(10)`) with timeouts; fresh temp dir per
  run; Docker tags under `whiteout-vectors.local/<case>:t-<random>` cleaned up with
  `docker rm -f` / `docker rmi -f`. Docker export runtime-injected entries are filtered in
  `adapters/base.py`; vectors must not use those paths. crane and Docker use an
  uncompressed docker-archive conversion; Syft compares path/kind/symlink only (no content).
- **Tools are pinned by version and SHA-256** in `experiments/fetch_tools.sh` and
  `experiments/check_crane_versions.py`. Keep `.runtime/` gitignored; never commit binaries,
  caches, or temp layouts.
- **Live tests fail rather than skip** when tools/Docker are absent; default `uv run pytest`
  deselects `live` via `addopts = "-m 'not live' -ra"`. Do not weaken live assertions to
  work around a broken environment without documenting it.
- **No paid APIs, no secrets, no services/timers/ports, no GPU, no live upstream
  issue/PR filing.** Findings are candidates unless maintainer-confirmed; state prior art
  honestly (see `reports/findings.md`).
- **Git/release flow:** `main` is protected by CI expectations; tag `v0.1.0` exists and is
  released. Keep tree clean; CI `.github/workflows/ci.yml` has `offline` and `live` jobs.

## Current snapshot (v0.1.0)

80 cases (65 MUST / 5 SHOULD / 10 unspecified); 4 adapters (umoci 0.6.0, Docker Engine
29.1.3 containerd snapshotter, crane 0.22.1, Syft 1.58.0); 320 runs → 272 pass, 22
divergence_must, 15 divergence_should, 11 observations; 37 minimized fixtures. Details in
`reports/findings.md`; regenerate rather than editing.
