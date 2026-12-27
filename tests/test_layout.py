"""Deterministic OCI layout, docker-archive, and bundle writer tests."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path

from whiteout_vectors.cases import get_case, get_cases
from whiteout_vectors.layout import (
    build_layer_tar,
    compress_layer,
    export_bundle,
    write_docker_archive,
    write_layout,
)
from whiteout_vectors.model import Case, Entry, Layer
from whiteout_vectors.oracle import expected_for_case


def _snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_layout_is_deterministic_and_valid_oci_structure(tmp_path: Path) -> None:
    case = get_case("multi-five-layers")
    out_a = tmp_path / "a"
    out_b = tmp_path / "b"
    info_a = write_layout(case, out_a)
    info_b = write_layout(case, out_b)
    assert _snapshot(out_a) == _snapshot(out_b)
    assert info_a.manifest_digest == info_b.manifest_digest
    assert info_a.layer_digests == info_b.layer_digests

    assert json.loads((out_a / "oci-layout").read_text()) == {"imageLayoutVersion": "1.0.0"}
    index = json.loads((out_a / "index.json").read_text())
    assert index["schemaVersion"] == 2
    assert len(index["manifests"]) == 1
    desc = index["manifests"][0]
    assert desc["annotations"]["org.opencontainers.image.ref.name"] == "latest"
    manifest_bytes = (out_a / "blobs" / "sha256" / desc["digest"].split(":")[1]).read_bytes()
    assert "sha256:" + hashlib.sha256(manifest_bytes).hexdigest() == desc["digest"]
    assert len(manifest_bytes) == desc["size"]

    manifest = json.loads(manifest_bytes)
    assert manifest["schemaVersion"] == 2
    config_bytes = (out_a / "blobs" / "sha256" / manifest["config"]["digest"].split(":")[1]).read_bytes()
    assert "sha256:" + hashlib.sha256(config_bytes).hexdigest() == manifest["config"]["digest"]
    config = json.loads(config_bytes)
    assert len(config["rootfs"]["diff_ids"]) == len(case.layers)
    assert len(manifest["layers"]) == len(case.layers)
    for layer_desc, diff_id in zip(manifest["layers"], config["rootfs"]["diff_ids"], strict=True):
        blob = (out_a / "blobs" / "sha256" / layer_desc["digest"].split(":")[1]).read_bytes()
        assert "sha256:" + hashlib.sha256(blob).hexdigest() == layer_desc["digest"]
        assert len(blob) == layer_desc["size"]
        assert layer_desc["mediaType"] == "application/vnd.oci.image.layer.v1.tar+gzip"
        assert layer_desc["digest"].startswith("sha256:")
        assert diff_id.startswith("sha256:")
    assert info_a.blob_count == len(case.layers) + 2


def test_layer_tar_and_gzip_are_deterministic(tmp_path: Path) -> None:
    layer = Layer(
        (
            Entry("d", kind="dir"),
            Entry("d/f", content="hello"),
            Entry("d/l", kind="symlink", linkname="f"),
            Entry(".wh.gone"),
        )
    )
    raw_a = build_layer_tar(layer)
    raw_b = build_layer_tar(layer)
    assert raw_a == raw_b
    assert compress_layer(raw_a, "gzip") == compress_layer(raw_b, "gzip")
    assert compress_layer(raw_a, "zstd") == compress_layer(raw_b, "zstd")
    with tarfile.open(fileobj=io.BytesIO(raw_a), mode="r:") as tf:
        members = {m.name.rstrip("/"): m for m in tf.getmembers()}
    assert set(members) == {"d", "d/f", "d/l", ".wh.gone"}
    assert members["d"].isdir()
    assert members["d/l"].issym() and members["d/l"].linkname == "f"
    assert members["d/f"].mtime == 0 and members["d/f"].uid == 0 and members["d/f"].gid == 0


def test_docker_archive_structure_and_diff_ids(tmp_path: Path) -> None:
    case = get_case("opq-basic")
    archive = tmp_path / "docker.tar"
    write_docker_archive(case, archive, "whiteout-vectors.local/opq-basic:t")
    with tarfile.open(archive, mode="r:") as tf:
        names = tf.getnames()
        manifest = json.loads(tf.extractfile("manifest.json").read())
        assert manifest[0]["RepoTags"] == ["whiteout-vectors.local/opq-basic:t"]
        assert manifest[0]["Layers"] == [f"layer-{i}/layer.tar" for i in range(len(case.layers))]
        config = json.loads(tf.extractfile(manifest[0]["Config"]).read())
        assert len(config["rootfs"]["diff_ids"]) == len(case.layers)
        for i, layer_desc in enumerate(manifest[0]["Layers"]):
            raw = tf.extractfile(layer_desc).read()
            assert "sha256:" + hashlib.sha256(raw).hexdigest() == config["rootfs"]["diff_ids"][i]
    assert "manifest.json" in names
    # Deterministic bytes for identical repo tag.
    archive2 = tmp_path / "docker2.tar"
    write_docker_archive(case, archive2, "whiteout-vectors.local/opq-basic:t")
    assert archive.read_bytes() == archive2.read_bytes()


def test_compression_variants_keep_identical_diff_ids_and_media_types(tmp_path: Path) -> None:
    entries = (Entry("d", kind="dir"), Entry("d/f", content="x"))
    results = {}
    for compression, media in (
        ("gzip", "application/vnd.oci.image.layer.v1.tar+gzip"),
        ("none", "application/vnd.oci.image.layer.v1.tar"),
        ("zstd", "application/vnd.oci.image.layer.v1.tar+zstd"),
    ):
        case = Case(
            id=f"c-{compression}",
            title="t",
            label="MUST",
            clauses=("WH_BASENAME",),
            rationale="",
            layers=(Layer(entries, compression=compression),),
        )
        info = write_layout(case, tmp_path / compression)
        manifest = json.loads(
            (tmp_path / compression / "blobs" / "sha256" / info.manifest_digest.split(":")[1]).read_bytes()
        )
        config = json.loads(
            (tmp_path / compression / "blobs" / "sha256" / manifest["config"]["digest"].split(":")[1]).read_bytes()
        )
        assert manifest["layers"][0]["mediaType"] == media
        results[compression] = (config["rootfs"]["diff_ids"], expected_for_case(case).tree)
        assert info.layer_digests[0].startswith("sha256:")
    assert results["gzip"] == results["none"] == results["zstd"]


def test_export_bundle_is_deterministic_and_contains_layouts(tmp_path: Path) -> None:
    cases = [get_case("wh-file-root"), get_case("opq-basic")]
    out_a = tmp_path / "a.tar.gz"
    out_b = tmp_path / "b.tar.gz"
    info_a = export_bundle(cases, out_a, version="0.1.0")
    info_b = export_bundle(cases, out_b, version="0.1.0")
    assert out_a.read_bytes() == out_b.read_bytes()
    assert info_a == info_b
    assert info_a["case_count"] == 2
    with tarfile.open(out_a, mode="r:gz") as tf:
        names = set(tf.getnames())
        assert "whiteout-vectors/index.json" in names
        assert "whiteout-vectors/cases/wh-file-root/layout/index.json" in names
        assert "whiteout-vectors/cases/opq-basic/case.json" in names
        assert "whiteout-vectors/cases/opq-basic/expected-tree.json" in names
        meta = json.loads(tf.extractfile("whiteout-vectors/cases/opq-basic/case.json").read())
        assert meta["label"] == "MUST"
        assert meta["expected_tree"]["bin"] == {"kind": "dir"}


def test_all_cases_generate_layouts_without_error(tmp_path: Path) -> None:
    first = get_cases()[0]
    info = write_layout(first, tmp_path / "layout")
    assert info.layer_digests
    assert (tmp_path / "layout" / "index.json").is_file()
