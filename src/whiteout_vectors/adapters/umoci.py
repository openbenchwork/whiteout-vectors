"""umoci adapter: `umoci unpack --rootless` into an OCI runtime bundle."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from ..layout import PreparedCase
from ..model import Capabilities
from .base import Adapter, AdapterRun, filesystem_tree, run_command, tail


class UmociAdapter(Adapter):
    name = "umoci"
    capabilities = Capabilities(kinds=True, content=True, symlinks=True)
    transport_note = "OCI image layout directory; umoci unpack --rootless (root: without --rootless)"

    def binary_name(self) -> str:
        return "umoci"

    def _detect_version(self, binary: Path) -> str:
        rc, out, err, timed_out = run_command([str(binary), "--version"], timeout=10)
        if rc == 0:
            first = out.decode("utf-8", errors="replace").strip().splitlines()
            if first:
                return first[0].strip()
        return f"unknown (rc={rc}, err={tail(err, 120)})"

    def run(self, prepared: PreparedCase, timeout: float, tool_dir: Path | None = None) -> AdapterRun:
        binary = self.binary(tool_dir)
        if binary is None:
            return self.unavailable(tool_dir)
        version = self.version(tool_dir)
        work = prepared.layout.directory.parent
        bundle = work / "umoci-bundle"
        if bundle.exists():
            shutil.rmtree(bundle)
        cmd = [str(binary), "unpack"]
        # Rootless unpack is the normal path for non-root users; root does not
        # need (and some kernels reject) rootless re-exec.
        if os.geteuid() != 0:
            cmd.append("--rootless")
        cmd += ["--image", f"{prepared.layout.directory}:{prepared.layout.tag}", str(bundle)]
        rc, _out, err, timed_out = run_command(cmd, timeout=timeout)
        if timed_out:
            return AdapterRun(self.name, version, "timeout", detail=tail(err), command=cmd)
        if rc != 0:
            return AdapterRun(
                self.name,
                version,
                "error",
                returncode=rc,
                detail=tail(err or "umoci unpack exited nonzero"),
                command=cmd,
            )
        rootfs = bundle / "rootfs"
        if not rootfs.is_dir():
            return AdapterRun(
                self.name,
                version,
                "error",
                returncode=rc,
                detail="umoci unpack succeeded but bundle/rootfs is missing",
                command=cmd,
            )
        tree = filesystem_tree(rootfs)
        return AdapterRun(self.name, version, "tree", tree=tree, returncode=0, command=cmd)
