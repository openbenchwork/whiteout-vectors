"""Shared adapter plumbing: binary lookup, low-priority subprocesses, tree parsing."""

from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import subprocess
import tarfile
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from ..layout import PreparedCase, sanitize_relpath
from ..model import Capabilities, ObservedNode


@dataclass
class AdapterRun:
    adapter: str
    tool_version: str
    outcome: str  # "tree" | "error" | "timeout" | "unavailable"
    tree: dict[str, ObservedNode] | None = None
    returncode: int | None = None
    detail: str = ""
    command: list[str] = field(default_factory=list)
    stdin_path: str | None = None


def tail(text: str, limit: int = 1200) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return "..." + text[-limit:]


_TMP_PATH_RE = re.compile(r"/(?:var/lib/containerd/tmpmounts|tmp|var/tmp)/[^\s\"':;,)]+")
_CONTAINERD_MOUNT_RE = re.compile(r"containerd-mount\d+")
_SNAPSHOT_ID_RE = re.compile(r"/snapshots/\d+/")
_EXTRACT_ID_RE = re.compile(r"extract-\d+-[A-Za-z0-9]+")


def sanitize_detail(text: str) -> str:
    """Remove random temp paths/IDs from tool error messages so reports are deterministic."""
    cleaned = _TMP_PATH_RE.sub("<tmp-path>", text)
    cleaned = _CONTAINERD_MOUNT_RE.sub("containerd-mount<tmp>", cleaned)
    cleaned = _SNAPSHOT_ID_RE.sub("/snapshots/<id>/", cleaned)
    return _EXTRACT_ID_RE.sub("extract-<id>", cleaned)


def find_binary(name: str, tool_dir: Path | None = None) -> Path | None:
    """Locate a tool binary in ``tool_dir`` (or $WHITEOUT_TOOLS_DIR), then PATH."""
    if tool_dir is None:
        env_dir = os.environ.get("WHITEOUT_TOOLS_DIR")
        if env_dir:
            tool_dir = Path(env_dir)
    if tool_dir is not None:
        candidate = Path(tool_dir) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    found = shutil.which(name)
    return Path(found) if found else None


def _child_setup() -> None:  # pragma: no cover - runs in forked child
    try:
        os.nice(10)
    except OSError:
        pass


def run_command(
    cmd: list[str],
    timeout: float,
    *,
    env: dict[str, str] | None = None,
    stdin_path: Path | None = None,
    cwd: Path | None = None,
) -> tuple[int | None, bytes, str, bool]:
    """Run a command at low priority.

    Returns ``(returncode, stdout, stderr_text, timed_out)``.  ``returncode`` is
    ``None`` when the command timed out or could not be executed.
    """
    stdin_fh = None
    try:
        if stdin_path is not None:
            stdin_fh = open(stdin_path, "rb")
        proc = subprocess.run(
            cmd,
            stdin=stdin_fh if stdin_fh is not None else subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            env=env,
            cwd=str(cwd) if cwd else None,
            preexec_fn=_child_setup,
        )
        return (
            proc.returncode,
            proc.stdout,
            proc.stderr.decode("utf-8", errors="replace"),
            False,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or b""
        err = (exc.stderr or b"").decode("utf-8", errors="replace")
        return None, out, err + f"\n[timeout after {timeout:.1f}s]", True
    except OSError as exc:
        return None, b"", f"exec failed: {exc}", False
    finally:
        if stdin_fh is not None:
            stdin_fh.close()


class Adapter(ABC):
    """Interface implemented by every real-tool adapter."""

    name: str
    capabilities: Capabilities = Capabilities()
    #: Adapter uses a docker-archive conversion of the OCI layout (documented in report).
    transport_note: str = ""

    def __init__(self) -> None:
        self._version_cache: dict[str, str] = {}

    @abstractmethod
    def binary_name(self) -> str: ...

    def binary(self, tool_dir: Path | None = None) -> Path | None:
        return find_binary(self.binary_name(), tool_dir)

    def available(self, tool_dir: Path | None = None) -> bool:
        return self.binary(tool_dir) is not None

    @abstractmethod
    def _detect_version(self, binary: Path) -> str: ...

    def version(self, tool_dir: Path | None = None) -> str:
        binary = self.binary(tool_dir)
        if binary is None:
            return "unavailable"
        key = str(binary)
        if key not in self._version_cache:
            self._version_cache[key] = self._detect_version(binary)
        return self._version_cache[key]

    def unavailable(self, tool_dir: Path | None = None) -> AdapterRun:
        return AdapterRun(
            adapter=self.name,
            tool_version="unavailable",
            outcome="unavailable",
            detail=f"binary {self.binary_name()!r} not found (tool_dir={tool_dir})",
        )

    @abstractmethod
    def run(self, prepared: PreparedCase, timeout: float, tool_dir: Path | None = None) -> AdapterRun: ...

    def run_timed(self, prepared: PreparedCase, timeout: float, tool_dir: Path | None = None) -> AdapterRun:
        started = time.monotonic()
        binary = self.binary(tool_dir)
        if binary is None:
            return self.unavailable(tool_dir)
        run = self.run(prepared, timeout, tool_dir)
        _ = started
        return run


def tar_tree_from_bytes(data: bytes) -> dict[str, ObservedNode]:
    """Parse a flattened rootfs tar stream into an observed tree."""
    tree: dict[str, ObservedNode] = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
        for member in tf:
            path = sanitize_relpath(member.name)
            if path == "":
                continue
            if member.isdir():
                tree[path] = ObservedNode(kind="dir")
            elif member.issym():
                tree[path] = ObservedNode(kind="symlink", linkname=member.linkname)
            elif member.isreg():
                fh = tf.extractfile(member)
                digest = hashlib.sha256()
                if fh is not None:
                    while True:
                        chunk = fh.read(65536)
                        if not chunk:
                            break
                        digest.update(chunk)
                tree[path] = ObservedNode(kind="file", sha256=digest.hexdigest())
            elif member.islnk():
                tree[path] = ObservedNode(kind="file", sha256=None)
            else:
                tree[path] = ObservedNode(kind="other")
    return tree


def filesystem_tree(root: Path) -> dict[str, ObservedNode]:
    """Walk an unpacked rootfs directory without following symlinks."""
    tree: dict[str, ObservedNode] = {}

    def walk(directory: Path, prefix: str) -> None:
        with os.scandir(directory) as it:
            entries = sorted(it, key=lambda e: e.name)
        for entry in entries:
            rel = f"{prefix}/{entry.name}" if prefix else entry.name
            if entry.is_symlink():
                tree[rel] = ObservedNode(kind="symlink", linkname=os.readlink(entry.path))
            elif entry.is_dir(follow_symlinks=False):
                tree[rel] = ObservedNode(kind="dir")
                walk(Path(entry.path), rel)
            elif entry.is_file(follow_symlinks=False):
                digest = hashlib.sha256()
                with open(entry.path, "rb") as fh:
                    while True:
                        chunk = fh.read(65536)
                        if not chunk:
                            break
                        digest.update(chunk)
                tree[rel] = ObservedNode(kind="file", sha256=digest.hexdigest())
            else:
                tree[rel] = ObservedNode(kind="other")

    walk(Path(root), "")
    return tree


# Files and directories Docker Engine injects into every container created from
# an image (bind mounts / .dockerenv / etc).  They are not part of the image
# layers, so the docker adapter removes them before comparing trees.
DOCKER_RUNTIME_FILES = {
    ".dockerenv",
    "dev/console",
    "etc/hostname",
    "etc/hosts",
    "etc/resolv.conf",
    "etc/mtab",
}
DOCKER_RUNTIME_DIRS = {"dev", "dev/pts", "dev/shm", "proc", "sys"}
DOCKER_RUNTIME_ROOTS = {"dev", "proc", "sys"}


def filter_docker_runtime(tree: dict[str, ObservedNode]) -> dict[str, ObservedNode]:
    """Remove Docker's synthetic container runtime entries from an export tree."""
    filtered: dict[str, ObservedNode] = {}
    for path, node in tree.items():
        if path in DOCKER_RUNTIME_FILES:
            continue
        if path in DOCKER_RUNTIME_DIRS:
            continue
        if any(path.startswith(root + "/") for root in DOCKER_RUNTIME_ROOTS):
            continue
        filtered[path] = node
    # Docker always injects files under /etc (hosts, hostname, resolv.conf,
    # mtab).  Drop /etc only when nothing else under /etc remains.
    etc_children = [p for p in filtered if p.startswith("etc/")]
    if "etc" in filtered and not etc_children:
        del filtered["etc"]
    # Drop /dev/pts etc. parent already done; prune nothing else.
    return filtered
