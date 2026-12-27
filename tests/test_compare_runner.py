"""Tree comparison and run classification tests (no external tools)."""

from __future__ import annotations

from whiteout_vectors.adapters.base import AdapterRun, sanitize_detail
from whiteout_vectors.cases import get_case
from whiteout_vectors.compare import compare_trees, content_sha256
from whiteout_vectors.model import Capabilities, Node, ObservedNode
from whiteout_vectors.oracle import expected_for_case
from whiteout_vectors.runner import classify


def _expected():
    return {
        "d": Node("dir"),
        "d/f": Node("file", content="hello"),
        "d/l": Node("symlink", linkname="f"),
    }


def _observed_full():
    return {
        "d": ObservedNode(kind="dir"),
        "d/f": ObservedNode(kind="file", sha256=content_sha256("hello")),
        "d/l": ObservedNode(kind="symlink", linkname="f"),
    }


def test_compare_match_and_each_mismatch_kind() -> None:
    caps = Capabilities(kinds=True, content=True, symlinks=True)
    assert compare_trees(_expected(), _observed_full(), caps).match

    missing = _observed_full()
    del missing["d/f"]
    c = compare_trees(_expected(), missing, caps)
    assert not c.match and c.missing == ["d/f"] and "missing=d/f" in c.summary()

    unexpected = _observed_full()
    unexpected["d/extra"] = ObservedNode(kind="dir")
    c = compare_trees(_expected(), unexpected, caps)
    assert c.unexpected == ["d/extra"]

    kind = _observed_full()
    kind["d/f"] = ObservedNode(kind="dir")
    c = compare_trees(_expected(), kind, caps)
    assert c.kind_mismatch == [{"path": "d/f", "expected": "file", "observed": "dir"}]

    content = _observed_full()
    content["d/f"] = ObservedNode(kind="file", sha256=content_sha256("other"))
    c = compare_trees(_expected(), content, caps)
    assert [d["path"] for d in c.content_mismatch] == ["d/f"]

    link = _observed_full()
    link["d/l"] = ObservedNode(kind="symlink", linkname="elsewhere")
    c = compare_trees(_expected(), link, caps)
    assert [d["path"] for d in c.link_mismatch] == ["d/l"]


def test_compare_respects_capabilities_for_path_only_and_no_content() -> None:
    path_caps = Capabilities(kinds=False, content=False, symlinks=False)
    observed = {
        "d": ObservedNode(kind=None),
        "d/f": ObservedNode(kind=None),
        "d/l": ObservedNode(kind=None),
    }
    comp = compare_trees(_expected(), observed, path_caps)
    assert comp.match and comp.path_only
    case = get_case("wh-file-root")
    status, comp2, detail = classify(
        case,
        expected_for_case(case),
        AdapterRun(
            "path-only-tool",
            "1",
            "tree",
            tree={
                "keep": ObservedNode(kind=None),
                "file1": ObservedNode(kind="file", sha256="wrong"),
            },
        ),
        path_caps,
    )
    # "file1" is unexpected (whiteout not applied); kind/content differences are ignored.
    assert status == "divergence_must" and comp2 is not None and comp2.path_only
    assert comp2.unexpected == ["file1"] and comp2.kind_mismatch == [] and comp2.content_mismatch == []
    case_ok = get_case("wh-spec-example")
    exp_ok = expected_for_case(case_ok)
    obs_ok = {p: ObservedNode(kind=None) for p in exp_ok.tree}
    status, _, detail = classify(case_ok, exp_ok, AdapterRun("path-only-tool", "1", "tree", tree=obs_ok), path_caps)
    assert status == "pass" and "path-only" in detail

    # Wrong kinds/content are ignored when the adapter cannot observe them.
    observed2 = {
        "d": ObservedNode(kind="file"),
        "d/f": ObservedNode(kind="dir"),
        "d/l": ObservedNode(kind="file"),
    }
    assert compare_trees(_expected(), observed2, path_caps).match

    syft_caps = Capabilities(kinds=True, content=False, symlinks=True)
    observed3 = {
        "d": ObservedNode(kind="dir"),
        "d/f": ObservedNode(kind="file", sha256=None),
        "d/l": ObservedNode(kind="symlink", linkname="f"),
    }
    assert compare_trees(_expected(), observed3, syft_caps).match


def test_classify_pass_divergence_should_and_tool_error() -> None:
    case = get_case("wh-file-root")
    expected = expected_for_case(case)
    caps = Capabilities()
    ok_run = AdapterRun("x", "1", "tree", tree={"keep": ObservedNode(kind="file", sha256=content_sha256("k"))})
    status, comp, detail = classify(case, expected, ok_run, caps)
    assert status == "pass" and comp is not None and comp.match and "match" in detail

    wrong_run = AdapterRun(
        "x",
        "1",
        "tree",
        tree={"keep": ObservedNode(kind="file", sha256="bad"), "file1": ObservedNode(kind="file", sha256="x")},
    )
    status, comp, _detail = classify(case, expected, wrong_run, caps)
    assert status == "divergence_must" and comp is not None and comp.content_mismatch

    err_run = AdapterRun("x", "1", "error", returncode=1, detail="boom")
    status, comp, detail = classify(case, expected, err_run, caps)
    assert (status, comp) == ("divergence_must", None) and "tool error" in detail

    invalid = get_case("should-empty-wh-root")
    inv_expected = expected_for_case(invalid)
    assert inv_expected.outcome == "error"
    status, _, _ = classify(invalid, inv_expected, err_run, caps)
    assert status == "pass"
    status, _, detail = classify(invalid, inv_expected, AdapterRun("x", "1", "tree", tree={}), caps)
    assert status == "divergence_should" and "instead of an error" in detail

    unspecified = get_case("edge-wh-nonexistent")
    status, _, _ = classify(unspecified, expected_for_case(unspecified), err_run, caps)
    assert status == "observation"

    unavail = AdapterRun("x", "unavailable", "unavailable", detail="missing binary")
    status, _, _ = classify(case, expected, unavail, caps)
    assert status == "unavailable"
    timeout = AdapterRun("x", "1", "timeout", detail="timed out")
    status, _, detail = classify(case, expected, timeout, caps)
    assert status == "divergence_must" and "timeout" in detail


def test_docker_temp_paths_are_sanitized_from_details() -> None:
    raw = (
        "mount callback failed on /var/lib/containerd/tmpmounts/containerd-mount2880337150: "
        "failed call to UtimesNanoAt for /var/lib/containerd/tmpmounts/containerd-mount2880337150/d: "
        "no such file or directory (also /tmp/xyz123/file; snapshot "
        "/var/lib/containerd/io.containerd.snapshotter.v1.overlayfs/snapshots/7527/fs/d; "
        "extract-157467016-VOGk)"
    )
    cleaned = sanitize_detail(raw)
    assert "2880337150" not in cleaned and "xyz123" not in cleaned
    assert "7527" not in cleaned and "VOGk" not in cleaned
    assert "<tmp-path>" in cleaned and "/snapshots/<id>/" in cleaned and "extract-<id>" in cleaned
    assert cleaned.endswith("extract-<id>)")
    assert "failed on <tmp-path>: failed call" in cleaned
    case = get_case("wh-file-root")
    run = AdapterRun("docker", "1", "error", returncode=1, detail=raw)
    status, _, detail = classify(case, expected_for_case(case), run, Capabilities())
    assert status == "divergence_must" and "2880337150" not in detail and "<tmp-path>" in detail


def test_summarize_statuses_counts() -> None:
    case = get_case("wh-file-root")
    expected = expected_for_case(case)
    runs = [
        AdapterRun("u", "1", "tree", tree={"keep": ObservedNode(kind="file", sha256=content_sha256("k"))}),
        AdapterRun("c", "1", "error", returncode=2, detail="x"),
    ]
    out = [classify(case, expected, r, Capabilities())[0] for r in runs]
    assert out == ["pass", "divergence_must"]
