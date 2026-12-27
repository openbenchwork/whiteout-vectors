"""Syft adapter (anchore/syft): file cataloger over an OCI layout directory.

Syft's default file-metadata selection is owned-by-package, which yields no
files for images without packages.  Setting SYFT_FILE_METADATA_SELECTION=all
and selecting the file-metadata cataloger makes Syft report the final,
squashed file tree with entry types and symlink destinations, but without file
contents.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from ..layout import PreparedCase, sanitize_relpath
from ..model import Capabilities, ObservedNode
from .base import Adapter, AdapterRun, run_command, tail

SYFT_TYPE_MAP = {
    "Directory": "dir",
    "RegularFile": "file",
    "SymbolicLink": "symlink",
    "CharacterDevice": "other",
    "BlockDevice": "other",
    "Fifo": "other",
    "Socket": "other",
}


class SyftAdapter(Adapter):
    name = "syft"
    capabilities = Capabilities(kinds=True, content=False, symlinks=True)
    transport_note = (
        "oci-dir:<layout>; --select-catalogers +file-metadata-cataloger; path+kind+symlink compare (no content)"
    )

    def binary_name(self) -> str:
        return "syft"

    def _detect_version(self, binary: Path) -> str:
        rc, out, err, _ = run_command([str(binary), "version"], timeout=15)
        if rc == 0:
            text = out.decode("utf-8", errors="replace")
            for line in text.splitlines():
                if line.strip().startswith("Version:"):
                    return f"syft {line.split(':', 1)[1].strip()}"
            return f"syft {text.strip().splitlines()[0] if text.strip() else 'unknown'}"
        return f"unknown (rc={rc}, err={tail(err, 120)})"

    def run(self, prepared: PreparedCase, timeout: float, tool_dir: Path | None = None) -> AdapterRun:
        binary = self.binary(tool_dir)
        if binary is None:
            return self.unavailable(tool_dir)
        version = self.version(tool_dir)
        cmd = [
            str(binary),
            "scan",
            f"oci-dir:{prepared.layout.directory}",
            "--select-catalogers",
            "+file-metadata-cataloger",
            "-o",
            "syft-json",
            "-q",
        ]
        env = dict(os.environ)
        env["SYFT_FILE_METADATA_SELECTION"] = "all"
        env["SYFT_CHECK_FOR_APP_UPDATE"] = "false"
        env["SYFT_PARALLELISM"] = "1"
        rc, out, err, timed_out = run_command(cmd, timeout=timeout, env=env)
        if timed_out:
            return AdapterRun(self.name, version, "timeout", detail=tail(err), command=cmd)
        if rc != 0:
            return AdapterRun(
                self.name,
                version,
                "error",
                returncode=rc,
                detail=tail(err or "syft scan exited nonzero"),
                command=cmd,
            )
        try:
            doc = json.loads(out.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            return AdapterRun(
                self.name,
                version,
                "error",
                returncode=rc,
                detail=f"could not parse syft JSON: {exc}",
                command=cmd,
            )
        tree: dict[str, ObservedNode] = {}
        for item in doc.get("files", []) or []:
            loc = item.get("location") or {}
            raw_path = loc.get("path") or ""
            path = sanitize_relpath(raw_path)
            if path == "":
                continue
            meta = item.get("metadata") or {}
            kind = SYFT_TYPE_MAP.get(str(meta.get("type")), "other")
            linkname = meta.get("linkDestination") if kind == "symlink" else None
            tree[path] = ObservedNode(kind=kind, sha256=None, linkname=linkname)
        return AdapterRun(self.name, version, "tree", tree=tree, returncode=0, command=cmd)
