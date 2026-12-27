# Findings — whiteout-vectors v0.1.0

Date: 2026-12-27. Authoring host: HP EliteDesk, Linux x86_64, Python 3.12 (uv).
Spec snapshot: `opencontainers/image-spec` `layer.md` at commit
`4feed4a6674e59d301b9294f187ac46acb2de99f` (2026-10-22), raw SHA-256
`e4bcea539746c5a63d707d9b7d1dab55990a7d2dc33a2d181d87b7636aa8092f`.

All numbers below come from the checked-in generated reports:
[`summary.json`](summary.json), [`results.csv`](results.csv), [`report.md`](report.md),
[`minimized/`](minimized/), and [`crane-version-matrix.json`](crane-version-matrix.json).
The generator is `experiments/run_live.py`; do not hand-edit generated tables/numbers.
Method and label rubric are in [`../docs/methodology.md`](../docs/methodology.md).

## 1. Headline numbers

- Corpus: **80 cases** — 65 `MUST`, 5 `SHOULD`, 10 `unspecified`.
- Adapters (pinned): **umoci 0.6.0**, **Docker Engine 29.1.3** (`overlayfs` driver via
  `io.containerd.snapshotter.v1`), **crane 0.22.1** (go-containerregistry), **Syft 1.58.0**.
- Matrix: **320 runs** = 272 `pass`, **22 `divergence_must`**, **15 `divergence_should`**,
  11 `observation`, 0 `unavailable`, 0 timeouts.
- Distinct MUST-divergent cases: **19** (11 crane-only/overlap + 11 Docker-only/overlap; 3
  cases fail both Docker and crane for different reasons).
- Minimized fixtures: **37** (22 MUST + 15 SHOULD), 246 extra adapter runs, max 17 runs per
  fixture, 0 truncated at the 80-run budget.
- **CI reproduction:** the GitHub Actions `live` job (`ubuntu-latest` → Ubuntu 26.04,
  Docker Engine 29.4.2 with `overlayfs` / `io.containerd.snapshotter.v1`, same pinned
  umoci 0.6.0 / crane 0.22.1 / Syft 1.58.0) reproduced the **identical matrix counts**
  (272 pass, 22 MUST divergences, 15 SHOULD divergences, 11 observations) and the same
  per-case failures on 2026-12-27 (run
  <https://github.com/openbenchwork/whiteout-vectors/actions/runs/52149934739>; CI report
  is an artifact, not committed). The Docker findings therefore reproduce across Docker
  29.1.3 (authoring host) and 29.4.2 (CI) with the containerd snapshotter.

| Adapter | Version | pass | MUST div. | SHOULD div. | observations |
|---|---|---:|---:|---:|---:|
| umoci | 0.6.0 | 73 | 0 | 5 | 2 |
| docker | 29.1.3 [overlayfs (containerd snapshotter)] | 65 | 11 | 0 | 4 |
| crane | 0.22.1 | 62 | 11 | 5 | 2 |
| syft | 1.58.0 | 72 | 0 | 5 | 3 |

umoci 0.6.0 passed **all 65 MUST cases** in this corpus (rootless unpack locally). Syft
passed all 65 MUST cases on path + kind + symlink comparison.

## 2. Findings

### F1. crane (go-containerregistry) 0.22.1 drops same-layer files/dirs added after their whiteout

- **Cases (11 MUST):** `wh-dir-to-file`, `wh-file-to-dir`, `wh-file-readd-modified`,
  `wh-dir-recreated-tree`, `same-wh-then-symlink`, `same-explicit-wh-then-opq-after`,
  `same-file-replaces-dir`, `same-mixed-two-files`, `multi-type-flip`,
  `multi-nested-parent-deleted`, `multi-symlink-dir-replaced`.
- **Minimal reproducer** (`reports/minimized/wh-file-readd-modified--crane.json`): a
  single layer with entries `.wh.f` then `f`; expected tree `{f}`, crane export tree empty.
  Also `wh-dir-to-file` → one layer `[.wh.d, d]`, expected file `d`, observed empty;
  `wh-dir-recreated-tree` → one layer `[.wh.d, d/]`, expected directory `d`, observed empty.
- **Mechanism:** source inspection of `pkg/v1/mutate/mutate.go` in v0.22.1 shows
  `extractLayer` walks layers in reverse and tar entries forward, records `.wh.f` as a
  tombstone in `fileMap["f"] = true`, and then skips the later same-layer `f` entry because
  `fileMap` already has the path (`if _, ok := fileMap[name]; ok && !tombstone { continue }`).
  This hides a same-layer file whenever the whiteout precedes it, which is the canonical
  order the spec recommends (L274) and the same-layer rule forbids hiding (L251–L252).
- **Ordering isolation:** crane passes `same-file-then-wh` (file before whiteout) and all
  opaque-ordering cases (`same-opq-after-child`, `same-opq-spec-example-after`), and fails
  `same-mixed-two-files` only for the file whose whiteout precedes it.
- **Version check** (`experiments/check_crane_versions.py`, evidence in
  `crane-version-matrix.json`): the same-layer bug reproduces on crane **0.20.6, 0.21.9,
  0.22.0 and 0.22.1** — it is not a new regression in 0.22.x. The opaque-ordering/root
  gaps seen in 0.20.6 (`same-opq-after-child`, `same-opq-and-explicit-wh`, `opq-root` fail)
  are fixed by 0.21.9.
- **Status:** candidate; **not maintainer-confirmed**. Bounded search of
  `repo:google/go-containerregistry whiteout` found #2029 (open; deleted files persist in
  `crane export`), #1897 (closed; opaque directory whiteouts), #1623 (closed; single-layer
  whiteout export), #977 (open; hardlink then remove) — no exact issue for this same-layer
  ordering case was identified, but absence is not proof of novelty. Same bug class as the
  proposal's cited tacklebox #611, composefs-rs #13, abigate #52.

### F2. Docker Engine 29.1.3 (containerd snapshotter) errors on whiteout-after-same-layer-entry

- **Cases (6 MUST):** `same-file-then-wh`, `same-dir-then-wh`,
  `same-file-then-wh-nonexistent`, `same-opq-and-explicit-wh`, `same-mixed-two-files`,
  `multi-combined-same-layer`.
- **Observed:** `docker create` exits 1 during layer application:
  `apply layer error for "": failed to extract layer sha256:…: failed to convert whiteout
  file ".wh.f": file exists`. Load succeeds; the error occurs when the layer is applied.
  In the minimized directory variant (`[d/, .wh.d]`), Docker instead reports
  `mount callback failed on <tmp>: failed call to UtimesNanoAt for <tmp>/d: no such file or
  directory`; both are non-zero layer-apply errors and are counted as tool errors. Random
  containerd tmpmount paths are replaced by `<tmp-path>` in reports for determinism.
- **Minimized fixtures** preserve the tool-error mode: e.g.
  `same-file-then-wh--docker.json` = layer 0 empty, layer 1 `[f, .wh.f]` (2 entries, 2
  layers); `same-dir-then-wh--docker.json` = one layer `[d/, .wh.d]`.
- **Separate single-layer behaviour:** during minimization, a one-layer case `[f, .wh.f]`
  exits 0 but silently **drops `f`** from the exported tree (wrong tree instead of an
  error). The two-layer form (even with an empty base layer) errors. Both are wrong under
  L251–L252.
- **Caveat:** these cases put the whiteout after the same-layer file/dir, an ordering that
  L274 says generators SHOULD avoid. The same-layer retention rule itself is explicit
  (L251–L252), and the canonical order (whiteout before re-add) passes Docker on the
  explicit-whiteout cases. This is labelled MUST with the ordering note recorded in each
  case rationale.
- **Status:** candidate; **not maintainer-confirmed**; observed on Docker Engine 29.1.3
  (authoring host) and reproduced identically in CI on Docker Engine 29.4.2, both with the
  containerd image store (`io.containerd.snapshotter.v1`, `overlayfs`). Other Docker
  versions/storage drivers were not tested. GitHub issue search for the error text found
  unrelated "operation not permitted" reports, not this failure.

### F3. Docker ignores root-level opaque whiteouts

- **Cases (3 MUST):** `opq-root`, `opq-root-recreate`, `multi-root-opq-mid`.
- **Minimal reproducer** (`opq-root--docker.json`): layer 0 `[b/]`, layer 1
  `[.wh..wh..opq]`; expected empty tree, Docker export still contains `b/`. Subdirectory
  opaque whiteouts (`opq-basic`, `opq-lower-subdir-recreated`,
  `same-opq-spec-example-after`) pass.
- **Status:** candidate; not maintainer-confirmed; scoped to the Docker environments above
  (29.1.3 local, 29.4.2 CI, containerd snapshotter/overlayfs). umoci, crane 0.22.1 and Syft
  pass all three cases.

### F4. Docker keeps stale lower children when a directory is whited out and recreated in one layer

- **Cases (2 MUST):** `wh-dir-recreated-tree` (Docker: `unexpected=d/old,d/old/x`) and
  `multi-nested-parent-deleted` (Docker: `unexpected=a/b/new`).
- **Minimized Docker fixture:** layer 0 `[d/, d/old/]`, layer 1 `[.wh.d, d/]` → expected
  only `d/`, Docker export keeps `d/old/`. (For the same two cases crane drops the recreated
  entries instead — F1 — so both tools diverge for different reasons; umoci and Syft pass.)
- **Status:** candidate; not maintainer-confirmed; environment-scoped as in F2.

### F5. SHOULD: empty-basename `.wh.` markers are not rejected by umoci, crane or Syft

- **Cases (5 SHOULD):** `should-empty-wh-root`, `should-empty-wh-subdir`,
  `should-empty-wh-dot-slash`, `should-empty-wh-with-other-entries`,
  `should-empty-wh-in-opq-dir`.
- **Observed:** Docker returns an error for all five (0 SHOULD divergences; conforming to
  the SHOULD recommendation). umoci 0.6.0, crane 0.22.1 and Syft 1.58.0 exit 0 on all five.
  Syft additionally lists the invalid `.wh.` path in its output files (`observed paths:
  .wh., keep`), i.e. a marker-prefixed path leaks into its catalog; umoci and crane omit the
  marker from their trees.
- **Minimized fixtures:** e.g. a one-layer case whose only entry is `.wh.` (umoci/crane/
  Syft), or `[d/, d/.wh.]` for the subdirectory form.
- **Spec note:** the SHOULD-error sentence exists in pinned `main` (commit `4feed4a`) but is
  absent from tag v1.1.1. These are soft findings, not MUST violations.

### F6. Unspecified observations (not specification violations)

From the 10 `unspecified` cases (5 distinct cases produced differences; 11 adapter-pair
observations):

- **Opaque marker in a missing directory** (`edge-opq-missing-dir`): the oracle creates
  `newd/`; umoci, crane and Syft do not (Docker matches the oracle). Case note: spec does
  not say whether the marker creates a missing directory.
- **Explicit whiteout under an implicit new directory** (`edge-wh-implicit-newdir`): Docker
  creates `newd/`, while the oracle (and umoci/crane/Syft) treat an explicit whiteout as
  removal-only.
- **Implicit directory headers with whiteout recreation** (`edge-wh-implicit-parent-readd`):
  Docker errors (`mkparent .../d: not a directory`), crane misses `d,d/y` (its same-layer
  bug), Syft lists only `d` or misses paths.
- **Whiteout inside a same-layer-deleted directory** (`edge-wh-in-dir-deleted-same-layer`):
  Docker errors (`failed to convert whiteout file ".wh.d": file exists`).
- **Whiteout path whose parent is a lower-layer symlink** (`edge-symlink-parent-whiteout`,
  security-relevant, spec silent): umoci follows the symlink directory component and deletes
  `real/x`; Docker replaces symlink `link` with a real directory (`kind=link(symlink->dir)`);
  Syft drops `link` from its listing; crane resolves lexically (matches oracle: symlink and
  `real/x` both remain). This case is intentionally unspecified, but tools disagreeing about
  whether deletion traverses lower-layer symlinks is worth maintainer attention.

## 3. Success, kill, and prior-art status (honest)

- **Proposal success bar:** "at least 5 new confirmed bugs, and 3 projects using the vectors
  in CI." **Not met.** We have 22 MUST-divergent adapter pairs (19 distinct cases) and 15
  SHOULD non-compliances, but none were filed upstream or confirmed by maintainers, and no
  external project uses the vectors in CI yet. "New" is therefore unconfirmed.
- **Proposal kill bar:** "fewer than 3 new divergences across 7 tools by the end of week 3,
  or an equivalent suite turns up in umoci or containers/storage." **Not met as stated, but
  only 4 of 7 tools were run.** 22 MUST divergences across 2 of 4 tools exceeds the numeric
  divergence threshold; no equivalent cross-tool OCI whiteout suite was found in a bounded
  search (tar-minefield is single-archive only; umoci has its own unit tests but not a shared
  corpus and passed all MUST cases here). This release should be read as a scoped,
  reproducible first cut, not a completed 7-tool study.
- **Prior-art status by item:**
  - crane same-layer bug: same class as tacklebox #611 (closed), composefs-rs #13 (closed),
    abigate #52 (closed); candidate, not maintainer-confirmed, no exact go-containerregistry
    issue found in bounded search; persists in crane 0.20.6–0.22.1.
  - Docker/containerd failures (F2–F4): candidate, environment-specific, not
    maintainer-confirmed.
  - `.wh.` non-rejection: SHOULD-level soft finding; Docker conforms; sentence is newer than
    image-spec v1.1.1.
  - Unspecified observations: informational interoperability differences only.

## 4. What was run / not run

Run locally on 2026-12-27 (see methodology §9):

- 80 cases × 4 adapters = 320 runs; all four adapters available, 0 timeouts/errors outside
  classified tool divergences.
- 37 minimizations (22 MUST + 15 SHOULD), 80-run budget; 246 runs, 0 truncated.
- crane 0.20.6 / 0.21.9 / 0.22.0 / 0.22.1 on 8 cases (`crane-version-matrix.json`).
- Offline unit tests (59) and live tests (6) locally; CI live job on Ubuntu 26.04 with
  Docker Engine 29.4.2 ran the same pinned tools plus the runner's Docker Engine, reproduced
  the identical matrix counts/per-case results, and wrote `reports-ci/` as an artifact
  (run 52149934739, success, 2026-12-27).

Not run: Podman, Buildah, BuildKit, `ctr` directly, Trivy, OSV-Scanner, OSV-Scalibr,
skopeo; Docker with other versions/storage drivers; rootful umoci locally; hardlink/device/
xattr/mtime/uid checks; signatures; non-Linux platforms; upstream issue/PR filing.

## 5. Reproduce

```bash
uv sync --locked
bash experiments/fetch_tools.sh .runtime/tools   # pinned umoci, crane, syft (SHA-256 verified)
uv run python experiments/run_live.py --tool-dir .runtime/tools --out-dir reports
uv run python experiments/check_crane_versions.py --out reports/crane-version-matrix.json
uv run pytest -m live
```
