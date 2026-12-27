"""Deterministic OCI image layout and docker-archive writers."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import posixpath
import shutil
import tarfile
from dataclasses import dataclass
from pathlib import Path

import zstandard as zstd

from .model import Case, Entry, Expected, Layer, Node
from .oracle import expected_for_case, tree_to_jsonable

TAG = "latest"
OCI_LAYOUT_VERSION = "1.0.0"
OCI_MANIFEST_MEDIA_TYPE = "application/vnd.oci.image.manifest.v1+json"
OCI_INDEX_MEDIA_TYPE = "application/vnd.oci.image.index.v1+json"
OCI_CONFIG_MEDIA_TYPE = "application/vnd.oci.image.config.v1+json"
LAYER_MEDIA_TYPES = {
    "gzip": "application/vnd.oci.image.layer.v1.tar+gzip",
    "none": "application/vnd.oci.image.layer.v1.tar",
    "zstd": "application/vnd.oci.image.layer.v1.tar+zstd",
}
FIXED_MTIME = 0


def canonical_json(obj: object) -> bytes:
    """Deterministic JSON bytes used for configs, manifests, and indexes."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _tarinfo_for(entry: Entry) -> tarfile.TarInfo:
    name = entry.path
    if entry.kind == "dir" and not name.endswith("/"):
        name += "/"
    info = tarfile.TarInfo(name)
    info.mtime = FIXED_MTIME
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    if entry.kind == "dir":
        info.type = tarfile.DIRTYPE
        info.mode = entry.mode if entry.mode is not None else 0o755
        info.size = 0
    elif entry.kind == "symlink":
        info.type = tarfile.SYMTYPE
        info.linkname = entry.linkname or ""
        info.mode = entry.mode if entry.mode is not None else 0o777
        info.size = 0
    else:
        info.type = tarfile.REGTYPE
        info.mode = entry.mode if entry.mode is not None else 0o644
        info.size = len(entry.content.encode("utf-8"))
    return info


def build_layer_tar(layer: Layer) -> bytes:
    """Build the uncompressed, deterministic tar bytes for one layer."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for entry in layer.entries:
            info = _tarinfo_for(entry)
            if entry.kind == "file":
                tf.addfile(info, io.BytesIO(entry.content.encode("utf-8")))
            else:
                tf.addfile(info)
    return buf.getvalue()


def compress_layer(raw_tar: bytes, compression: str) -> bytes:
    if compression == "none":
        return raw_tar
    if compression == "gzip":
        return gzip.compress(raw_tar, compresslevel=9, mtime=0)
    if compression == "zstd":
        cctx = zstd.ZstdCompressor(level=3)
        return cctx.compress(raw_tar)
    raise ValueError(f"unsupported layer compression: {compression!r}")


@dataclass(frozen=True)
class PreparedLayout:
    """Paths and digests for one generated OCI layout."""

    directory: Path
    tag: str
    manifest_digest: str
    config_digest: str
    layer_digests: tuple[str, ...]
    blob_count: int


@dataclass(frozen=True)
class PreparedCase:
    """Everything adapters may need for one case run."""

    case: Case
    expected: Expected
    layout: PreparedLayout
    docker_archive: Path
    repo_tag: str


@dataclass(frozen=True)
class _Blob:
    digest: str
    size: int
    data: bytes


def _store_blob(blobs_dir: Path, data: bytes) -> _Blob:
    hexdigest = sha256_hex(data)
    path = blobs_dir / hexdigest
    if not path.exists():
        path.write_bytes(data)
    return _Blob(f"sha256:{hexdigest}", len(data), data)


def _descriptor(media_type: str, blob: _Blob, **extra: object) -> dict[str, object]:
    desc: dict[str, object] = {
        "mediaType": media_type,
        "digest": blob.digest,
        "size": blob.size,
    }
    desc.update(extra)
    return desc


def write_layout(case: Case, out_dir: Path) -> PreparedLayout:
    """Write a deterministic OCI image layout for ``case`` into ``out_dir``."""
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    blobs_dir = out_dir / "blobs" / "sha256"
    blobs_dir.mkdir(parents=True, exist_ok=True)

    diff_ids: list[str] = []
    layer_descs: list[dict[str, object]] = []
    layer_digests: list[str] = []
    raw_tars: list[bytes] = []
    for layer in case.layers:
        raw_tar = build_layer_tar(layer)
        raw_tars.append(raw_tar)
        diff_ids.append("sha256:" + sha256_hex(raw_tar))
        compressed = compress_layer(raw_tar, layer.compression)
        blob = _store_blob(blobs_dir, compressed)
        desc = _descriptor(LAYER_MEDIA_TYPES[layer.compression], blob)
        layer_descs.append(desc)
        layer_digests.append(blob.digest)

    config = {
        "architecture": "amd64",
        "os": "linux",
        "config": {"Cmd": ["/bin/true"]},
        "rootfs": {"type": "layers", "diff_ids": diff_ids},
    }
    config_blob = _store_blob(blobs_dir, canonical_json(config))
    manifest = {
        "schemaVersion": 2,
        "mediaType": OCI_MANIFEST_MEDIA_TYPE,
        "config": _descriptor(OCI_CONFIG_MEDIA_TYPE, config_blob),
        "layers": layer_descs,
    }
    manifest_blob = _store_blob(blobs_dir, canonical_json(manifest))
    index = {
        "schemaVersion": 2,
        "mediaType": OCI_INDEX_MEDIA_TYPE,
        "manifests": [
            _descriptor(
                OCI_MANIFEST_MEDIA_TYPE,
                manifest_blob,
                platform={"architecture": "amd64", "os": "linux"},
                annotations={"org.opencontainers.image.ref.name": TAG},
            )
        ],
    }
    (out_dir / "index.json").write_bytes(canonical_json(index))
    (out_dir / "oci-layout").write_bytes(canonical_json({"imageLayoutVersion": OCI_LAYOUT_VERSION}))
    blob_count = len([p for p in blobs_dir.iterdir() if p.is_file()])
    return PreparedLayout(
        directory=out_dir,
        tag=TAG,
        manifest_digest=manifest_blob.digest,
        config_digest=config_blob.digest,
        layer_digests=tuple(layer_digests),
        blob_count=blob_count,
    )


def write_docker_archive(case: Case, tar_path: Path, repo_tag: str) -> None:
    """Write a docker-archive (``docker load``) tar for ``case``.

    The archive always stores uncompressed layer tars, regardless of the
    compression used inside the OCI layout, so docker and crane exercise the
    same filesystem changeset independent of compression support.
    """
    tar_path = Path(tar_path)
    layer_tars = [build_layer_tar(layer) for layer in case.layers]
    diff_ids = ["sha256:" + sha256_hex(raw) for raw in layer_tars]
    config = {
        "architecture": "amd64",
        "os": "linux",
        "config": {"Cmd": ["/bin/true"]},
        "rootfs": {"type": "layers", "diff_ids": diff_ids},
    }
    config_bytes = canonical_json(config)
    config_name = sha256_hex(config_bytes) + ".json"
    layer_names: list[str] = []
    with tarfile.open(tar_path, mode="w", format=tarfile.PAX_FORMAT) as tf:
        for index, raw_tar in enumerate(layer_tars):
            name = f"layer-{index}/layer.tar"
            info = tarfile.TarInfo(name)
            info.mtime = FIXED_MTIME
            info.mode = 0o644
            info.size = len(raw_tar)
            tf.addfile(info, io.BytesIO(raw_tar))
            layer_names.append(name)
        info = tarfile.TarInfo(config_name)
        info.mtime = FIXED_MTIME
        info.mode = 0o644
        info.size = len(config_bytes)
        tf.addfile(info, io.BytesIO(config_bytes))
        manifest = [
            {
                "Config": config_name,
                "RepoTags": [repo_tag],
                "Layers": layer_names,
            }
        ]
        manifest_bytes = json.dumps(manifest, separators=(",", ":")).encode("utf-8")
        info = tarfile.TarInfo("manifest.json")
        info.mtime = FIXED_MTIME
        info.mode = 0o644
        info.size = len(manifest_bytes)
        tf.addfile(info, io.BytesIO(manifest_bytes))


def case_metadata(case: Case, expected: Expected) -> dict[str, object]:
    """JSON-serializable description of a case and its expected tree."""
    return {
        "id": case.id,
        "title": case.title,
        "label": case.label,
        "clauses": list(case.clauses),
        "rationale": case.rationale,
        "expect_error": case.expect_error,
        "tags": list(case.tags),
        "notes": case.notes,
        "layers": [
            {
                "compression": layer.compression,
                "entries": [
                    {
                        "path": e.path,
                        "kind": e.kind,
                        **({"content": e.content} if e.kind == "file" else {}),
                        **({"linkname": e.linkname} if e.kind == "symlink" else {}),
                    }
                    for e in layer.entries
                ],
            }
            for layer in case.layers
        ],
        "expected_outcome": expected.outcome,
        "expected_error": expected.error,
        "expected_tree": tree_to_jsonable(expected.tree),
    }


def _add_tree_to_tar(tf: tarfile.TarFile, root: Path, arc_prefix: str) -> None:
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        info = tarfile.TarInfo(f"{arc_prefix}/{rel}")
        info.mtime = FIXED_MTIME
        info.uid = 0
        info.gid = 0
        info.uname = ""
        info.gname = ""
        if path.is_dir():
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            info.size = 0
            tf.addfile(info)
        else:
            data = path.read_bytes()
            info.type = tarfile.REGTYPE
            info.mode = 0o644
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


def export_bundle(cases: list[Case], out_path: Path, version: str = "0.1.0") -> dict[str, object]:
    """Export all cases as a deterministic tar.gz release bundle."""
    import tempfile

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    index_cases: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory(prefix="whiteout-bundle-") as tmp:
        tmp_path = Path(tmp)
        bundle_root = tmp_path / "bundle"
        bundle_root.mkdir()
        for case in cases:
            expected = expected_for_case(case)
            case_dir = bundle_root / "cases" / case.id
            case_dir.mkdir(parents=True)
            layout = write_layout(case, case_dir / "layout")
            meta = case_metadata(case, expected)
            meta["manifest_digest"] = layout.manifest_digest
            meta["layer_digests"] = list(layout.layer_digests)
            (case_dir / "case.json").write_bytes(canonical_json(meta) + b"\n")
            (case_dir / "expected-tree.json").write_bytes(canonical_json(tree_to_jsonable(expected.tree)) + b"\n")
            index_cases.append(
                {
                    "id": case.id,
                    "title": case.title,
                    "label": case.label,
                    "manifest_digest": layout.manifest_digest,
                    "expected_outcome": expected.outcome,
                }
            )
        bundle_info = {
            "schema": "whiteout-vectors-bundle/1",
            "version": version,
            "tag": TAG,
            "case_count": len(cases),
            "cases": index_cases,
        }
        (bundle_root / "index.json").write_bytes(canonical_json(bundle_info) + b"\n")
        with open(out_path, "wb") as raw_fh:
            with gzip.GzipFile(filename="", fileobj=raw_fh, mode="wb", mtime=0) as gz:
                with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tf:
                    _add_tree_to_tar(tf, bundle_root, "whiteout-vectors")
    return bundle_info


def prepare_case(case: Case, work_dir: Path, repo_tag: str) -> PreparedCase:
    """Write layout and docker archive for one case under ``work_dir``."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    layout = write_layout(case, work_dir / "layout")
    docker_archive = work_dir / "docker-archive.tar"
    write_docker_archive(case, docker_archive, repo_tag)
    return PreparedCase(
        case=case,
        expected=expected_for_case(case),
        layout=layout,
        docker_archive=docker_archive,
        repo_tag=repo_tag,
    )


def sanitize_relpath(path: str) -> str:
    """Posix-normalize an observed path without allowing escapes."""
    p = path.lstrip("/")
    while p.startswith("./"):
        p = p[2:]
    p = p.rstrip("/")
    if p in ("", "."):
        return ""
    p = posixpath.normpath(p)
    if p == ".." or p.startswith("../"):
        return ""
    return p


def tree_nodes_from_tree(tree: dict[str, Node]) -> dict[str, Node]:
    return tree
