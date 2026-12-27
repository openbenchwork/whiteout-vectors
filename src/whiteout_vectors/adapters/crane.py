"""crane adapter (google/go-containerregistry): `crane export - out.tar`.

crane export flattens the image with go-containerregistry's mutate.Extract
whiteout handling.  crane does not read OCI layout directories by reference, so
the adapter feeds it a docker-archive tar of the same layers on stdin.
"""

from __future__ import annotations

from pathlib import Path

from ..layout import PreparedCase
from ..model import Capabilities
from .base import Adapter, AdapterRun, run_command, tail, tar_tree_from_bytes


class CraneAdapter(Adapter):
    name = "crane"
    capabilities = Capabilities(kinds=True, content=True, symlinks=True)
    transport_note = "docker-archive conversion on stdin -> crane export - <out.tar>"

    def binary_name(self) -> str:
        return "crane"

    def _detect_version(self, binary: Path) -> str:
        rc, out, err, _ = run_command([str(binary), "version"], timeout=10)
        if rc == 0:
            text = out.decode("utf-8", errors="replace").strip()
            if text:
                return f"crane {text.splitlines()[0].strip()}"
        return f"unknown (rc={rc}, err={tail(err, 120)})"

    def run(self, prepared: PreparedCase, timeout: float, tool_dir: Path | None = None) -> AdapterRun:
        binary = self.binary(tool_dir)
        if binary is None:
            return self.unavailable(tool_dir)
        version = self.version(tool_dir)
        work = prepared.layout.directory.parent
        out_tar = work / "crane-export.tar"
        if out_tar.exists():
            out_tar.unlink()
        cmd = [str(binary), "export", "-", str(out_tar)]
        rc, _out, err, timed_out = run_command(cmd, timeout=timeout, stdin_path=prepared.docker_archive)
        if timed_out:
            return AdapterRun(
                self.name,
                version,
                "timeout",
                detail=tail(err),
                command=cmd,
                stdin_path=str(prepared.docker_archive),
            )
        if rc != 0:
            return AdapterRun(
                self.name,
                version,
                "error",
                returncode=rc,
                detail=tail(err or "crane export exited nonzero"),
                command=cmd,
                stdin_path=str(prepared.docker_archive),
            )
        if not out_tar.is_file():
            return AdapterRun(
                self.name,
                version,
                "error",
                returncode=rc,
                detail="crane export succeeded but output tarball is missing",
                command=cmd,
            )
        try:
            tree = tar_tree_from_bytes(out_tar.read_bytes())
        except Exception as exc:  # noqa: BLE001
            return AdapterRun(
                self.name,
                version,
                "error",
                returncode=rc,
                detail=f"could not parse crane export tar: {exc}",
                command=cmd,
            )
        return AdapterRun(self.name, version, "tree", tree=tree, returncode=0, command=cmd)
