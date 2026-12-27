# Methodology

This document records exactly how `whiteout-vectors` builds its cases, derives expected
trees, runs real tools, classifies divergence, minimizes fixtures, and what was (and was
not) tested. It is meant to let a maintainer reproduce or challenge every number in
[`reports/findings.md`](../reports/findings.md).

## 1. Specification snapshot and labeling

All expected trees come from the OCI image-spec layer rules in `layer.md`, pinned to
`opencontainers/image-spec` commit `4feed4a6674e59d301b9294f187ac46acb2de99f`
(2026-10-22), fetched 2026-12-27:

- URL: <https://github.com/opencontainers/image-spec/blob/4feed4a6674e59d301b9294f187ac46acb2de99f/layer.md>
- Raw `layer.md` SHA-256: `e4bcea539746c5a63d707d9b7d1dab55990a7d2dc33a2d181d87b7636aa8092f`
- Quoted clauses and line numbers live in [`src/whiteout_vectors/spec.py`](../src/whiteout_vectors/spec.py).

Note on revision: tag `v1.1.1` of `layer.md` (raw SHA-256
`5d65842c37a770fdd7e76993facea8c3e7256a0c0241ca38884dd52f67fb3e0f`) does **not** contain
the sentence "A `.wh.` file, without a basename to delete, is invalid and implementations
SHOULD return an error when encountering such an entry." That sentence is present in the
pinned `main` commit `4feed4a` and is the basis for the five `SHOULD` cases. All other
whiteout text used by the oracle is present in both revisions.

### Label rubric

Each of the 80 cases has exactly one label:

| Label | Meaning | Count |
|---|---|---:|
| `MUST` | Expected tree follows from an explicit MUST/MUST NOT clause, a definitional statement, or a worked example in the pinned `layer.md`. A divergence is a hard finding. | 65 |
| `SHOULD` | Expected outcome is a SHOULD recommendation in `layer.md` (return an error for empty-basename `.wh.`). | 5 |
| `unspecified` | `layer.md` states no rule for the interaction. The oracle picks one reasonable tree; divergence is an interoperability observation, not a specification violation. | 10 |

Where a case tests a tar ordering that `layer.md` discourages (`Implementations SHOULD
generate layers such that the whiteout files appear before sibling directory entries`,
L274) but the same-layer rule is explicit (L251-L252: whiteouts apply only to lower/parent
layers; same-layer files can only be hidden by whiteouts in subsequent layers), the case
is labelled `MUST` and the rationale records the SHOULD ordering caveat. This applies to
`same-file-then-wh`, `same-dir-then-wh`, `same-file-then-wh-nonexistent`,
`same-explicit-wh-then-opq-after`, `same-mixed-two-files`, `multi-combined-same-layer`.
The canonical, spec-recommended ordering (whiteout before a same-layer re-add) is covered
by `wh-file-readd-modified`, `wh-dir-to-file`, `wh-file-to-dir`, `wh-dir-recreated-tree`,
`same-wh-then-symlink`, `same-file-replaces-dir`, `multi-type-flip`,
`multi-nested-parent-deleted`, `multi-symlink-dir-replaced`.

Additional conservative choices:

- Opaque whiteout at the layer root (`opq-root`, `opq-root-recreate`, `multi-root-opq-mid`)
  is labelled `MUST` because the spec defines an opaque marker as hiding "all siblings ...
  in the lower layer", and root-level markers have root children as siblings. This is called
  out in the rationale because the spec's worked examples are for subdirectories.
- `fmt-zstd-layer` and `fmt-zstd-opq` are `unspecified`: `layer.md` defines `+zstd` media
  types but does not say every unpacker must support them, so rejecting zstd is recorded as
  an observation rather than a whiteout-spec violation.
- Missing-directory-header cases (`edge-*` tagged `implicit-dir`) and the lower-symlink
  parent case (`edge-symlink-parent-whiteout`, tagged `security`) are `unspecified`.
- Invalid `.wh.` cases all have `expect_error=True`; `validate_case` enforces that only
  SHOULD-labelled cases may expect an error and that they contain an invalid marker.

## 2. Vector corpus (80 cases)

The corpus is defined in [`src/whiteout_vectors/cases.py`](../src/whiteout_vectors/cases.py)
and loaded through `get_cases()`, which validates every case:

- 80 unique IDs: 65 MUST, 5 SHOULD, 10 unspecified.
- One to five layers per case; layers are gzip (default), uncompressed, or zstd.
- Whiteout entries are empty regular files in the category `file`.
- Every MUST/SHOULD case has explicit tar directory entries for every parent directory used
  in a layer, except where a case is explicitly tagged `implicit-dir` or `security`. This
  prevents a representational artifact (the oracle synthesizes implicit parent directories;
  tar-replay tools such as crane only emit directory headers present in the tar) from being
  counted as a whiteout divergence. The validator rejects a case missing an explicit parent
  directory entry. `edge-*` implicit-directory cases probe that artifact deliberately and
  are labelled `unspecified`.
- No layer contains duplicate tar paths (the spec forbids duplicate paths in a changeset).
- Cases avoid paths Docker injects at container runtime (`.dockerenv`, `/dev/*`, `/proc`,
  `/sys`, `/etc/hosts`, etc.).

Corpus groups and tags:

| Group | Representative cases | What it covers |
|---|---|---|
| Explicit whiteouts (`explicit`) | `wh-spec-example`, `wh-dir-tree`, `wh-file-to-dir`, `wh-dir-to-file`, `wh-symlink`, `wh-symlink-to-dir`, `wh-multi-dot-names`, `wh-spaces-unicode`, `wh-dot-slash-spec-style`, `wh-unlisted-descendants` | `.wh.<name>` deletes files, empty directories, recursive subtrees, symlinks (without touching targets), dotfiles, dotted/unicode names, `./`-prefixed paths; marker is never visible; type flips (dir↔file) remove before recreate |
| Same-layer rules (`same-layer`, `ordering`) | `wh-file-readd-modified`, `same-file-then-wh`, `same-dir-then-wh`, `same-wh-then-symlink`, `same-file-other-dir`, `same-file-then-wh-nonexistent`, `same-opq-then-child`, `same-opq-after-child`, `same-opq-spec-example-before/after`, `same-opq-and-explicit-wh`, `same-explicit-wh-then-opq-after`, `same-file-replaces-dir`, `same-mixed-two-files` | Whiteouts in a layer never hide additions from that same layer, in either tar order; opaque markers are applied first regardless of order (including the spec's verbatim `a/b/c/foo` + `a/.wh..wh..opq` example) |
| Opaque whiteouts (`opaque`) | `opq-basic`, `opq-explicit-equivalent`, `opq-recreate-children`, `opq-subdir-scope`, `opq-root`, `opq-root-recreate`, `opq-empty-dir-kept`, `opq-deep-descendants`, `opq-symlink-child`, `opq-dots-dir` | `.wh..wh..opq` hides all lower children and descendants in its directory only; keeps same-layer children; equivalent to explicit per-child whiteouts; root-level variant |
| Multi-layer overlays (`multi-layer`) | `multi-delete-readd-delete`, `multi-opq-readd-deep`, `multi-explicit-then-opq`, `multi-opq-then-child-whiteout`, `multi-type-flip`, `multi-nested-parent-deleted`, `multi-sibling-whiteouts`, `multi-combined-same-layer`, `multi-root-opq-mid`, `multi-five-layers`, `multi-symlink-dir-replaced`, `multi-opq-content-change` | 3-5 layer overlays combining deletions, re-additions, opaque clears, type flips, nested directories, and content replacement |
| Format variants (`format`) | `fmt-dot-slash-opq`, `fmt-uncompressed-layer`, `fmt-mixed-plain-gzip-opq`, `fmt-zstd-layer`, `fmt-zstd-opq` | `./` paths, uncompressed and zstd layer media types, mixed compressions |
| Unspecified edges (`edge`) | `edge-wh-nonexistent`, `edge-wh-implicit-newdir`, `edge-opq-implicit-dir-entry`, `edge-opq-missing-dir`, `edge-wh-implicit-parent-readd`, `edge-opq-redundant-explicit`, `edge-wh-in-dir-deleted-same-layer`, `edge-symlink-parent-whiteout` | Missing targets, implicit directory headers, opaque markers in missing directories, redundant markers, overlapping whiteouts, whiteout path whose parent is a lower-layer symlink |
| Invalid `SHOULD` cases (`should`, `invalid`) | `should-empty-wh-root`, `should-empty-wh-subdir`, `should-empty-wh-dot-slash`, `should-empty-wh-with-other-entries`, `should-empty-wh-in-opq-dir` | `.wh.` without basename; spec says invalid and implementations SHOULD return an error |

## 3. Oracle

[`src/whiteout_vectors/oracle.py`](../src/whiteout_vectors/oracle.py) applies a layer
changeset to the tree produced by lower layers:

1. Normalize each tar path (strip leading `./`, normalize separators, reject absolute paths
   or `..`). Classify basenames: `.wh..wh..opq` → opaque marker; `.wh.` → invalid marker;
   `.wh.<basename>` → explicit marker whose target is `<dirname>/<basename>`; anything else
   (including `wh.foo`, `file.wh.txt`, `.hidden`, `..wh.foo`) is a normal entry.
2. If any marker is invalid, the expected outcome is `error` (used only by the five SHOULD
   cases). Markers that are not empty regular files are rejected as oracle errors.
3. Apply **all opaque markers** in the layer to the lower tree: delete every path strictly
   below the marker's directory (or every path for a root marker) and ensure the directory
   exists.
4. Apply **all explicit whiteouts** in the layer to the lower tree only: delete the target
   path and, if it is a directory, its whole subtree.
5. Apply all non-marker entries in tar order:
   - directories: replace attributes if both old and new are directories (children kept),
     otherwise remove any existing non-directory path and create the directory;
   - files/symlinks: remove any existing path/subtree at that path, then create the entry;
   - missing parent directories are synthesized as directories.

Whiteout markers never enter the tree. This models the spec's lower-layer-only rule (L251),
same-layer rule (L252), and opaque-first ordering rule (L336) directly rather than
emulating any streaming tar extractor. Expected-tree comparison checks path set, entry kind
(directory/file/symlink), symlink target, and file content SHA-256 when the adapter can
observe them.

Notable oracle choices on `unspecified` cases:

- An opaque marker in a missing directory creates that directory (`edge-opq-missing-dir`,
  `edge-opq-implicit-dir-entry`).
- An explicit whiteout never creates parent directories and deleting a missing path is a
  no-op (`edge-wh-implicit-newdir`, `edge-wh-nonexistent`).
- A whiteout path is resolved lexically, not through a lower-layer symlink
  (`edge-symlink-parent-whiteout`).

## 4. Deterministic OCI layout generation

[`src/whiteout_vectors/layout.py`](../src/whiteout_vectors/layout.py):

- Layer tar entries use PAX format, `mtime=0`, `uid=gid=0`, empty `uname`/`gname`; regular
  files default mode `0644`, directories `0755`, symlinks `0777`. Entry order is exactly
  the case's order (ordering is part of what is tested).
- Compression: gzip level 9 with `mtime=0`; zstd level 3 via pinned `zstandard`; or none.
  Media types: `application/vnd.oci.image.layer.v1.tar+gzip`,
  `application/vnd.oci.image.layer.v1.tar`, `application/vnd.oci.image.layer.v1.tar+zstd`.
- Config (`application/vnd.oci.image.config.v1+json`) contains `architecture: amd64`,
  `os: linux`, `config.Cmd: ["/bin/true"]` (so Docker can create a container), and
  `rootfs.diff_ids` (SHA-256 of each uncompressed layer tar). No timestamps or history.
- Manifest (`application/vnd.oci.image.manifest.v1+json`) and index
  (`application/vnd.oci.image.index.v1+json`) use canonical sorted-key compact JSON. The
  index descriptor carries `org.opencontainers.image.ref.name: latest` and
  `platform: linux/amd64`. `oci-layout` is `{"imageLayoutVersion":"1.0.0"}`.
- All blobs are stored content-addressed under `blobs/sha256/`.
- A docker-archive conversion (`manifest.json`, `<config>.json`,
  `layer-<i>/layer.tar`) is written for adapters that cannot read OCI layout directories
  directly. It always stores uncompressed layer tars and the same `diff_ids`.
- `export_bundle` writes a deterministic `tar.gz` (gzip mtime 0, empty gzip filename, fixed
  tar mtimes, sorted paths) containing `cases/<id>/{layout,case.json,expected-tree.json}`
  and a bundle `index.json`.

Determinism is tested: writing a layout twice gives byte-identical files; writing a bundle
to two different output filenames gives byte-identical archives (the gzip header does not
embed the output filename).

## 5. Adapters

Adapters live in [`src/whiteout_vectors/adapters/`](../src/whiteout_vectors/adapters/).
Every subprocess is run with `os.nice(10)` at low priority and a per-run timeout. Each case
is prepared in a fresh temporary directory and removed afterwards. Docker images use tags
under `whiteout-vectors.local/<case>:t-<random>` and are removed with `docker rm -f` /
`docker rmi -f` in a cleanup step even on failure.

| Adapter | Pinned version (this report) | Input / command | Capabilities compared | Transport / normalization notes |
|---|---|---|---|---|
| `umoci` | 0.6.0 (static `umoci.linux.amd64`, SHA-256 `b51c267e…`) | OCI layout directory `umoci unpack --rootless --image <layout>:latest <bundle>` (rootful without `--rootless` when euid 0) | kind, content, symlink | Walks `bundle/rootfs` with `lstat`-style traversal (no symlink following); includes empty directories; hashes file contents |
| `docker` | Docker Engine 29.1.3, storage driver `overlayfs` via `io.containerd.snapshotter.v1` (containerd image store) | docker-archive → `docker load -i`, `docker create <tag>`, `docker export <container>` | kind, content, symlink | Docker injects runtime files (`.dockerenv`, `/dev/*`, `/proc`, `/sys`, `/etc/{hosts,hostname,resolv.conf,mtab}`) and an `/etc` directory; the adapter removes those known synthetic entries (dropping `/etc` only when no non-synthetic child remains). No vector uses those paths. |
| `crane` | 0.22.1 (go-containerregistry `crane`, Linux x86_64, SHA-256 `8e75c326…`) | `crane export - <out.tar>` with a docker-archive tar of the same layers on stdin | kind, content, symlink | `crane export` flattens layers using go-containerregistry's `mutate.Extract` whiteout handling. crane does not accept OCI layout directories as an image reference, hence the docker-archive conversion; the layer bytes (uncompressed changeset tars) are identical to the OCI layout's layers. |
| `syft` | 1.58.0 (static Linux amd64, SHA-256 `13015b73…`) | `syft scan oci-dir:<layout> --select-catalogers +file-metadata-cataloger -o syft-json -q` with `SYFT_FILE_METADATA_SELECTION=all`, `SYFT_CHECK_FOR_APP_UPDATE=false`, `SYFT_PARALLELISM=1` | kind, symlink (no content) | Syft reports the squashed file tree as JSON `files[]` with `metadata.type` and `linkDestination`. No file bytes/digests are compared because the file-metadata cataloger does not provide them reliably here. |
| `docker`/`crane` conversion caveat | | | | Because docker and crane consume an uncompressed docker-archive conversion, the two zstd cases exercise zstd parsing in `umoci` and `syft` only; this is a known limitation of those adapter transports. |

Docker create retry: in one of five full matrix runs on the authoring host, `docker create`
failed on `multi-combined-same-layer` with a containerd snapshotter bookkeeping error
(`failed to prepare extraction snapshot "extract-…": NotFound: parent snapshot … does not
exist`) instead of the deterministic layer-apply error; the same case succeeds immediately
on retry (15/15 isolated runs produce the layer-apply error). The docker adapter retries
`docker create` up to three times only for that transient snapshot-bookkeeping signature
(`is_transient_create_error`); whiteout/layer-apply errors are never retried. This is
documented as an environment flake, not a whiteout finding.

Adapters do not run automatically in the default (offline) test suite. Live tests are in
[`tests/test_live_tools.py`](../tests/test_live_tools.py) and are marked `live`; CI's
`live` job fetches the pinned binaries with `experiments/fetch_tools.sh` (which verifies the
extracted binary SHA-256 values), enables unprivileged user namespaces for rootless umoci,
and runs both `pytest -m live` and `experiments/run_live.py` to produce a CI artifact.

Tools considered but not included in v0.1.0:

- **Podman / Buildah**: not installed on the authoring host; local `unshare -Ur` fails
  (`/proc/self/uid_map: Operation not permitted`) and passwordless sudo is unavailable, so
  rootful/rootless container-storage paths could not be exercised locally. Only Ubuntu
  distro packages (not pinned static binaries) are readily available. Not run.
- **BuildKit**: no offline OCI-layout unpack-to-rootfs mode without a daemon/build graph;
  not run rather than mock.
- **Trivy / OSV-Scanner / OSV-Scalibr**: their image results are package/SBOM-layer
  observables, not complete file trees; making every vector file a detector canary would
  test scanner detectors rather than whiteout semantics. Not run. The cited OSV-Scalibr
  issue is prior art only.
- **skopeo**: `skopeo copy` validates/copies OCI layouts but does not apply layers to a
  rootfs; not an unpacker for this purpose.
- **go-containerregistry regression check**: crane 0.20.6, 0.21.9, 0.22.0 and 0.22.1 were
  additionally run on an 8-case subset by `experiments/check_crane_versions.py` (pinned
  binary SHA-256 values); evidence is in `reports/crane-version-matrix.json`. These older
  binaries are not part of the main adapter matrix.

## 6. Classification

For each `(case, adapter)` pair the runner produces one status:

| Status | Condition |
|---|---|
| `pass` | Expected tree matches observed (within adapter capabilities), or an `expect_error` case returned a non-zero outcome. |
| `divergence_must` | Label `MUST` and the tool errored/timed out, did not return an error when one was expected, or its tree differed from the oracle. |
| `divergence_should` | Label `SHOULD` and the tool did not return an error for an invalid `.wh.` marker. |
| `observation` | Label `unspecified` and the tool differed from the oracle's chosen tree or errored. |
| `unavailable` | Adapter binary not found (not counted as divergence). |

For `expect_error` cases, a tool returning any non-zero exit (at load, create, or export
stage) counts as returning an error; a tool returning exit 0 with a tree is a SHOULD
divergence regardless of what tree it reports, and the observed paths are recorded.

## 7. Minimizer

[`src/whiteout_vectors/minimize.py`](../src/whiteout_vectors/minimize.py) implements greedy
one-unit delta debugging:

- Search units are whole layers, single tar entries, then file content strings (shrunk to
  `"x"`).
- The predicate re-runs the adapter on the candidate case and requires the **same failure
  mode** as the initial run: a tool error stays a tool error (`outcome == "error"`), a tree
  mismatch stays a tree mismatch, and a SHOULD-error case stays "returned a tree instead of
  an error" with at least one invalid `.wh.` marker retained.
- Candidates must also stay structurally explicit: every parent directory of every entry
  must have an explicit directory tar entry in the same or a lower layer. Without this
  guard, the minimizer deleted directory headers and reduced real bugs to the implicit-
  parent representation mismatch (oracle synthesizes parent dirs; crane does not emit
  headers that were never in the tar). That artifact was observed during development and
  fixed before generating the checked-in reports.
- Budget: 80 adapter invocations per case/adapter pair; the number of runs is recorded in
  each fixture. Runs are deterministic for pinned tools.
- Checked-in fixtures are in `reports/minimized/<original-case>--<adapter>.json` with the
  minimized layers, expected tree, observed tree, comparison, status, detail, and run count.

## 8. Reports and determinism

`experiments/run_live.py` regenerates:

- `reports/summary.json` — spec snapshot, corpus counts, adapter versions/capabilities,
  status matrix, per-case matrix, MUST/SHOULD divergences with expected/observed trees,
  observations, and minimized fixture summaries.
- `reports/results.csv` — one row per adapter run.
- `reports/report.md` — human-readable tables and expected/observed trees for divergences.
- `reports/minimized/*.json` — minimized fixtures.

No wall-clock timestamps, hostnames, durations, or random temp paths are written into the
reports; tool error text is passed through `sanitize_detail` (replacing
`/var/lib/containerd/tmpmounts/containerd-mount<N>`, `/tmp/...` and `/var/tmp/...` paths
with `<tmp-path>`, overlayfs snapshot numbers `/snapshots/<N>/` with `/snapshots/<id>/`,
and transient `extract-<digits>-<suffix>` IDs with `extract-<id>`).
Ordering is fixed (corpus order, adapter order `umoci, docker, crane, syft`).
Tool version strings and error details from tools are included verbatim. Regenerating with
the same tool binaries and environment reproduces byte-identical report files (offline
tests check determinism of the report builder on synthetic runs; reports are regenerated
locally because Docker daemon state/version is environment-specific).

`reports/findings.md` is hand-written narrative referencing the generated numbers;
generated files were not edited by hand. `reports/crane-version-matrix.json` is generated by
`experiments/check_crane_versions.py`.

## 9. What was and was not run

Run (authoring host, 2026-12-27, Linux x86_64, Python 3.12 via uv, no GPU, processes niced):

- Full 80-case × 4-adapter matrix: 320 runs, completed without adapter timeouts or crashes.
- Minimization of all 37 divergent pairs (22 MUST + 15 SHOULD), 80-run budget each.
- crane 0.20.6, 0.21.9, 0.22.0, 0.22.1 on an 8-case subset.
- Offline unit tests (`uv run pytest`) and live tests (`uv run pytest -m live`) locally.
- CI (GitHub Actions `ubuntu-latest`, runner image Ubuntu 26.04): offline job (lint, 59 unit
  tests, build, CLI smoke) and live job (pinned tools fetched, Docker Engine 29.4.2 with
  `overlayfs` / `io.containerd.snapshotter.v1`, 6 live tests including the full 80×4 matrix
  and live minimizer, full-corpus report artifact). The CI matrix reproduced the identical
  status counts and per-case results as the authoring host (2026-12-27, run
  <https://github.com/openbenchwork/whiteout-vectors/actions/runs/52149934739>). The CI
  artifact is not committed; checked-in reports are from the authoring host.

Not run:

- Podman, Buildah, BuildKit, containerd CLI (`ctr`) directly, Trivy, OSV-Scanner,
  OSV-Scalibr, skopeo, ocirender, umoci's own test suite.
- Docker Engine with a non-containerd storage driver or other Docker versions locally
  (CI may use a different Docker build/storage driver; the CI artifact records it).
- Rootful umoci locally (no sudo); rootless umoci was used.
- Hardlinks, device nodes, FIFOs, xattrs, sparse files, uid/gid/mode/mtime comparisons,
  signature verification, non-Linux platforms, multi-arch images, duplicate-path tars, and
  path-traversal whiteout names such as `.wh...` or `.wh.../` (deliberately excluded;
  minimizer/adapters use fresh temp directories).
- Any upstream issue/PR filing or maintainer confirmation of findings.

## 10. Prior art and bounded search

- [tar-minefield](https://github.com/haampie/tar-minefield): verified README states 188
  cases across 21 implementations for single tar extraction; searched its code for
  whiteout references (only `contrib/matrix/runners/containerd/main.go` contains
  containerd runner code, no whiteout cases) — single-archive semantics, not OCI
  multi-layer whiteouts.
- [OCI image-spec layer.md](https://github.com/opencontainers/image-spec/blob/main/layer.md):
  defines the rules and worked examples; names no test suite.
- [ocirender](https://edera.dev/stories/rendering-oci-images-the-right-way-introducing-ocirender):
  private test suite cited by the proposal; not accessible/verified here.
- [tacklebox #611](https://github.com/tuna-os/tacklebox/issues/611) (closed): opaque whiteout
  deletes same-layer siblings preceding it in the tar.
- [composefs-rs PR #13](https://github.com/cgwalters-forge/composefs-rs/pull/13) (closed):
  "oci: Apply layer whiteouts per the OCI image spec".
- [abigate PR #52](https://github.com/dhjohan/abigate/pull/52) (closed): "whiteouts hide
  strictly lower layers only, per the OCI layer spec".
- [osv-scalibr #2591](https://github.com/google/osv-scalibr/issues/2591) (open): opaque
  whiteouts leave removed packages/advisories in image scans.
- [kubescape/node-agent PR #1085](https://github.com/kubescape/node-agent/pull/1085)
  (closed): apply overlay whiteouts when resolving image layers.
- go-containerregistry issues found by searching `repo:google/go-containerregistry whiteout`:
  [#2029](https://github.com/google/go-containerregistry/issues/2029) (open, deleted files
  persist in `crane export` with an opaque/dir-recreate Dockerfile), #1897 (closed, opaque
  directory whiteouts), #1623 (closed, single-layer whiteout export),
  [#977](https://github.com/google/go-containerregistry/issues/977) (open, hardlink then
  remove). No exact issue for the same-layer explicit-whiteout ordering bug was found in
  that bounded search; absence of an issue is not proof of novelty.
- umoci repository: `oci/layer/*_test.go` tests exist (including `unpack_test.go`,
  `tar_extract_test.go`); they were not audited line-by-line. umoci 0.6.0 passed all 65 MUST
  cases in this corpus.
- GitHub issue search for the containerd/Docker error text found reports of "failed to
  convert whiteout file" in unrelated environments (e.g. permission errors); no exact
  match for the same-layer ordering error was identified. Findings are candidate and not
  maintainer-confirmed.
