#!/usr/bin/env python3
"""Check crane (go-containerregistry) behaviour across pinned releases.

Downloads pinned release tarballs into .runtime/crane-<version>/ (verified by
SHA-256 of the extracted binary), runs a small case subset with the crane
adapter, and writes a deterministic JSON evidence file.

Usage:
    uv run python experiments/check_crane_versions.py --out reports/crane-version-matrix.json
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from whiteout_vectors.runner import run_matrix  # noqa: E402

CRANE_VERSIONS = {
    "0.20.6": {
        "url": "https://github.com/google/go-containerregistry/releases/download/v0.20.6/go-containerregistry_Linux_x86_64.tar.gz",
        "binary_sha256": "37bb5678107d75ef368793655ac8a6885d984733a1d5696150207ed3befd3ed3",
    },
    "0.21.9": {
        "url": "https://github.com/google/go-containerregistry/releases/download/v0.21.9/go-containerregistry_Linux_x86_64.tar.gz",
        "binary_sha256": "b0bb9155edd97f42f1f9438860b71e8d68177c5ca11536fe755e6b11aefa5f4d",
    },
    "0.22.0": {
        "url": "https://github.com/google/go-containerregistry/releases/download/v0.22.0/go-containerregistry_Linux_x86_64.tar.gz",
        "binary_sha256": "771ced475a87b8b2314b9f9de267264789b3297f34a6d5d8ab601e8482db4d94",
    },
    "0.22.1": {
        "url": "https://github.com/google/go-containerregistry/releases/download/v0.22.1/go-containerregistry_Linux_x86_64.tar.gz",
        "binary_sha256": "8e75c326adb43b053cfd78b9b987663f8f4fe4557f4d3915905643f25c730992",
    },
}
CASES = [
    "wh-file-readd-modified",
    "wh-dir-to-file",
    "same-wh-then-symlink",
    "same-file-then-wh",
    "same-opq-after-child",
    "same-opq-and-explicit-wh",
    "opq-root",
    "should-empty-wh-root",
]


def ensure_crane(version: str, tool_root: Path) -> Path:
    spec = CRANE_VERSIONS[version]
    tool_dir = tool_root / f"crane-{version}"
    binary = tool_dir / "crane"
    if binary.is_file():
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        if digest == spec["binary_sha256"]:
            return tool_dir
    tool_dir.mkdir(parents=True, exist_ok=True)
    print(f"downloading crane {version}...", file=sys.stderr)
    with urllib.request.urlopen(spec["url"], timeout=120) as response:
        archive = response.read()
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tf:
        member = tf.getmember("crane")
        data = tf.extractfile(member).read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != spec["binary_sha256"]:
        raise SystemExit(f"sha256 mismatch for crane {version}: {digest}")
    binary.write_bytes(data)
    binary.chmod(0o755)
    return tool_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool-root", type=Path, default=ROOT / ".runtime")
    parser.add_argument("--out", type=Path, default=ROOT / "reports" / "crane-version-matrix.json")
    parser.add_argument("--timeout", type=float, default=60.0)
    args = parser.parse_args(argv)

    versions: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory(prefix="whiteout-crane-versions-") as tmp:
        for version in CRANE_VERSIONS:
            tool_dir = ensure_crane(version, args.tool_root)
            runs = run_matrix(["crane"], CASES, timeout=args.timeout, tool_dir=tool_dir, work_root=Path(tmp))
            results = {}
            for run in runs:
                results[run.case_id] = {"status": run.status, "detail": run.detail}
            versions.append(
                {
                    "version": version,
                    "binary_sha256": CRANE_VERSIONS[version]["binary_sha256"],
                    "tool_version": runs[0].tool_version if runs else "unavailable",
                    "results": results,
                }
            )
            print(f"crane {version}: " + ", ".join(f"{r.case_id}={r.status}" for r in runs), file=sys.stderr)

    payload = {
        "schema": "whiteout-vectors-crane-version-matrix/1",
        "generated_by": "experiments/check_crane_versions.py",
        "cases": CASES,
        "versions": versions,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
