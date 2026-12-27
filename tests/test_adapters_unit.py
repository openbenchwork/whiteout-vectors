"""Adapter plumbing tests using synthetic tars and fake executables (offline)."""

from __future__ import annotations

import hashlib
import io
import os
import stat
import tarfile
from pathlib import Path

import pytest

from whiteout_vectors.adapters import ADAPTERS, get_adapter, resolve_adapter_names
from whiteout_vectors.adapters.base import (
    filesystem_tree,
    filter_docker_runtime,
    find_binary,
    tar_tree_from_bytes,
)
from whiteout_vectors.adapters.syft import SyftAdapter
from whiteout_vectors.adapters.umoci import UmociAdapter
from whiteout_vectors.cases import get_case
from whiteout_vectors.layout import prepare_case
from whiteout_vectors.model import ObservedNode


def _make_tar() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for name, kind, data, link in (
            ("./d", "dir", b"", ""),
            ("./d/f", "file", b"hello", ""),
            ("d/l", "symlink", b"", "f"),
            ("top", "file", b"", ""),
        ):
            info = tarfile.TarInfo(name)
            info.mtime = 0
            if kind == "dir":
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tf.addfile(info)
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = link
                tf.addfile(info)
            else:
                info.type = tarfile.REGTYPE
                info.mode = 0o644
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_tar_tree_from_bytes_parses_dirs_files_symlinks_and_dotslash() -> None:
    tree = tar_tree_from_bytes(_make_tar())
    assert set(tree) == {"d", "d/f", "d/l", "top"}
    assert tree["d"].kind == "dir"
    assert tree["d/f"].kind == "file"
    assert tree["d/f"].sha256 == hashlib.sha256(b"hello").hexdigest()
    assert tree["d/l"].kind == "symlink" and tree["d/l"].linkname == "f"
    assert tree["top"].sha256 == hashlib.sha256(b"").hexdigest()


def test_filesystem_tree_matches_tar_tree_on_disk(tmp_path: Path) -> None:
    root = tmp_path / "rootfs"
    (root / "d").mkdir(parents=True)
    (root / "d" / "f").write_bytes(b"hello")
    os.symlink("f", root / "d" / "l")
    (root / "top").write_bytes(b"")
    tree = filesystem_tree(root)
    assert set(tree) == {"d", "d/f", "d/l", "top"}
    assert tree["d"].kind == "dir"
    assert tree["d/f"].sha256 == hashlib.sha256(b"hello").hexdigest()
    assert tree["d/l"].linkname == "f"


def test_filter_docker_runtime_removes_synthetic_entries() -> None:
    tree = {
        ".dockerenv": ObservedNode(kind="file"),
        "dev": ObservedNode(kind="dir"),
        "dev/pts": ObservedNode(kind="dir"),
        "dev/console": ObservedNode(kind="file"),
        "proc": ObservedNode(kind="dir"),
        "sys": ObservedNode(kind="dir"),
        "etc": ObservedNode(kind="dir"),
        "etc/hostname": ObservedNode(kind="file"),
        "etc/hosts": ObservedNode(kind="file"),
        "etc/resolv.conf": ObservedNode(kind="file"),
        "etc/mtab": ObservedNode(kind="symlink", linkname="/proc/mounts"),
        "etc/config": ObservedNode(kind="file", sha256="abc"),
        "keep": ObservedNode(kind="file", sha256="def"),
    }
    filtered = filter_docker_runtime(tree)
    assert set(filtered) == {"etc", "etc/config", "keep"}

    only_synthetic_etc = {k: v for k, v in tree.items() if k.startswith("etc") and k != "etc/config"}
    filtered2 = filter_docker_runtime(only_synthetic_etc)
    assert filtered2 == {}


def test_adapter_availability_and_registry_helpers(tmp_path: Path) -> None:
    empty = tmp_path / "empty-tools"
    empty.mkdir()
    umoci = UmociAdapter()
    assert umoci.available(empty) is False
    run = umoci.unavailable(empty)
    assert run.outcome == "unavailable" and "not found" in run.detail
    assert find_binary("definitely-not-a-real-tool-xyz", empty) is None
    assert get_adapter("crane").name == "crane"
    with pytest.raises(KeyError):
        get_adapter("not-an-adapter")
    assert resolve_adapter_names(["crane"]) == ["crane"]
    assert resolve_adapter_names(None) == ["umoci", "docker", "crane", "syft"]
    assert "docker" in ADAPTERS


def _write_fake_syft(tool_dir: Path) -> None:
    script = tool_dir / "syft"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "if len(sys.argv) > 1 and sys.argv[1] == 'version':\n"
        "    print('Application: syft')\n"
        "    print('Version: 9.9.9-test')\n"
        "    sys.exit(0)\n"
        "print(json.dumps({'files': [\n"
        "  {'location': {'path': '/d'}, 'metadata': {'type': 'Directory'}},\n"
        "  {'location': {'path': '/d/f'}, 'metadata': {'type': 'RegularFile'}},\n"
        "  {'location': {'path': '/d/l'}, 'metadata': {'type': 'SymbolicLink', 'linkDestination': 'f'}},\n"
        "  {'location': {'path': '/.wh.ghost'}, 'metadata': {'type': 'RegularFile'}},\n"
        "]}))\n",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def test_syft_adapter_parses_json_kinds_and_symlinks_from_fake_binary(tmp_path: Path) -> None:
    tool_dir = tmp_path / "tools"
    tool_dir.mkdir()
    _write_fake_syft(tool_dir)
    adapter = SyftAdapter()
    assert adapter.available(tool_dir)
    assert adapter.version(tool_dir) == "syft 9.9.9-test"
    case = get_case("wh-file-root")
    prepared = prepare_case(case, tmp_path / "work", "whiteout-vectors.local/test:t")
    run = adapter.run(prepared, timeout=20, tool_dir=tool_dir)
    assert run.outcome == "tree" and run.tool_version == "syft 9.9.9-test"
    assert run.tree is not None
    assert run.tree["d"].kind == "dir"
    assert run.tree["d/f"].kind == "file" and run.tree["d/f"].sha256 is None
    assert run.tree["d/l"].kind == "symlink" and run.tree["d/l"].linkname == "f"
    assert ".wh.ghost" in run.tree
    assert adapter.capabilities.content is False
    assert adapter.capabilities.kinds is True


def test_docker_transient_snapshot_error_classification() -> None:
    from whiteout_vectors.adapters.docker import is_transient_create_error

    assert is_transient_create_error(
        'failed to prepare extraction snapshot "extract-157467016-VOGk sha256:x": '
        "NotFound: parent snapshot sha256:y does not exist: not found"
    )
    assert is_transient_create_error("parent snapshot sha256:y does not exist")
    assert not is_transient_create_error('failed to convert whiteout file ".wh.f": file exists')
    assert not is_transient_create_error("failed to extract layer sha256:x: mkparent /d: not a directory")


def test_fake_binary_missing_output_file_is_reported_as_error(tmp_path: Path) -> None:
    from whiteout_vectors.adapters.crane import CraneAdapter

    tool_dir = tmp_path / "tools"
    tool_dir.mkdir()
    script = tool_dir / "crane"
    script.write_text("#!/bin/sh\necho '0.0-fake'\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    case = get_case("wh-file-root")
    prepared = prepare_case(case, tmp_path / "work", "whiteout-vectors.local/test:t")
    run = CraneAdapter().run(prepared, timeout=20, tool_dir=tool_dir)
    # Fake crane prints version text for every invocation and writes no output tar.
    assert run.outcome == "error"
