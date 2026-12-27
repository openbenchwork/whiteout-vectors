"""Docker Engine adapter: docker load + create + export.

Docker Engine 29 on this host uses the containerd snapshotter storage driver
(io.containerd.snapshotter.v1 / overlayfs), so layer application goes through
containerd's archive unpacking path rather than a legacy graphdriver.
"""

from __future__ import annotations

import time
import uuid
from pathlib import Path

from ..layout import PreparedCase
from ..model import Capabilities
from .base import (
    Adapter,
    AdapterRun,
    filter_docker_runtime,
    run_command,
    tail,
    tar_tree_from_bytes,
)


def is_transient_create_error(stderr: str) -> bool:
    """Detect Docker containerd-snapshotter bookkeeping races (not whiteout results).

    Observed rarely during a full matrix run: `docker create` failed with
    `failed to prepare extraction snapshot "extract-...": NotFound: parent snapshot
    sha256:... does not exist` on a case that succeeds on immediate retry.  Retrying
    these storage-layer flakes keeps the vector evidence deterministic without
    masking the actual whiteout layer-apply errors (which are never retried).
    """
    return "failed to prepare extraction snapshot" in stderr or (
        "parent snapshot" in stderr and "does not exist" in stderr
    )


class DockerAdapter(Adapter):
    name = "docker"
    capabilities = Capabilities(kinds=True, content=True, symlinks=True)
    transport_note = "docker-archive conversion (uncompressed layer tars) -> docker load/create/export"

    def binary_name(self) -> str:
        return "docker"

    def _detect_version(self, binary: Path) -> str:
        rc, out, err, _ = run_command(
            [str(binary), "info", "--format", "{{.ServerVersion}}|{{.Driver}}|{{json .DriverStatus}}"],
            timeout=20,
        )
        if rc == 0:
            raw = out.decode("utf-8", errors="replace").strip()
            parts = raw.split("|", 2)
            server = parts[0] if parts else "unknown"
            driver = parts[1] if len(parts) > 1 else "?"
            status = parts[2] if len(parts) > 2 else ""
            storage = driver
            if "io.containerd.snapshotter" in status:
                storage = f"{driver} (containerd snapshotter)"
            return f"docker {server} [{storage}]"
        return f"unknown (rc={rc}, err={tail(err, 120)})"

    def run(self, prepared: PreparedCase, timeout: float, tool_dir: Path | None = None) -> AdapterRun:
        binary = self.binary(tool_dir)
        if binary is None:
            return self.unavailable(tool_dir)
        version = self.version(tool_dir)
        deadline = time.monotonic() + timeout
        token = uuid.uuid4().hex[:12]
        container = f"wv-{token}"
        tag = prepared.repo_tag

        def remaining() -> float:
            return max(1.0, deadline - time.monotonic())

        def cleanup() -> None:
            run_command([str(binary), "rm", "-f", container], timeout=15)
            run_command([str(binary), "rmi", "-f", tag], timeout=20)

        load_cmd = [str(binary), "load", "-i", str(prepared.docker_archive)]
        rc, _out, err, timed_out = run_command(load_cmd, timeout=remaining())
        if timed_out:
            cleanup()
            return AdapterRun(self.name, version, "timeout", detail=tail(err), command=load_cmd)
        if rc != 0:
            cleanup()
            return AdapterRun(
                self.name,
                version,
                "error",
                returncode=rc,
                detail="docker load failed: " + tail(err),
                command=load_cmd,
            )

        create_cmd = [str(binary), "create", "--name", container, tag]
        rc = 1
        err = ""
        timed_out = False
        for attempt in range(3):
            rc, _out, err, timed_out = run_command(create_cmd, timeout=remaining())
            if timed_out or rc == 0:
                break
            if attempt < 2 and is_transient_create_error(err):
                # containerd snapshotter bookkeeping race: remove any partial
                # container and retry the same create briefly.
                run_command([str(binary), "rm", "-f", container], timeout=10)
                time.sleep(0.3 * (attempt + 1))
                continue
            break
        if timed_out:
            cleanup()
            return AdapterRun(self.name, version, "timeout", detail=tail(err), command=create_cmd)
        if rc != 0:
            cleanup()
            return AdapterRun(
                self.name,
                version,
                "error",
                returncode=rc,
                detail="docker create failed: " + tail(err),
                command=create_cmd,
            )

        export_cmd = [str(binary), "export", container]
        rc, out, err, timed_out = run_command(export_cmd, timeout=remaining())
        cleanup()
        if timed_out:
            return AdapterRun(self.name, version, "timeout", detail=tail(err), command=export_cmd)
        if rc != 0:
            return AdapterRun(
                self.name,
                version,
                "error",
                returncode=rc,
                detail="docker export failed: " + tail(err),
                command=export_cmd,
            )
        try:
            tree = tar_tree_from_bytes(out)
        except Exception as exc:  # noqa: BLE001 - report unparsable tool output
            return AdapterRun(
                self.name,
                version,
                "error",
                returncode=rc,
                detail=f"could not parse docker export tar: {exc}",
                command=export_cmd,
            )
        tree = filter_docker_runtime(tree)
        return AdapterRun(self.name, version, "tree", tree=tree, returncode=0, command=export_cmd)
