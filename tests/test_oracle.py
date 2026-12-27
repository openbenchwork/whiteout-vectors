"""Unit tests for the expected-tree oracle (no external tools)."""

from __future__ import annotations

import pytest

from whiteout_vectors.cases import get_case
from whiteout_vectors.model import Case, Entry, Layer
from whiteout_vectors.oracle import (
    OracleError,
    apply_layer,
    classify_marker,
    expected_for_case,
    format_tree,
)


def _case(*layers: Layer) -> Case:
    return Case(id="t", title="t", label="MUST", clauses=("WH_BASENAME",), rationale="", layers=layers)


def _paths(case: Case) -> set[str]:
    return set(expected_for_case(case).tree)


def test_explicit_whiteout_removes_file_and_hides_marker() -> None:
    case = _case(
        Layer((Entry("file1", content="one"), Entry("keep", content="k"))),
        Layer((Entry(".wh.file1"),)),
    )
    exp = expected_for_case(case)
    assert exp.outcome == "tree"
    assert set(exp.tree) == {"keep"}
    assert ".wh.file1" not in exp.tree


@pytest.mark.parametrize(
    "second_layer",
    [
        (Entry(".wh.f"), Entry("f", content="new")),
        (Entry("f", content="new"), Entry(".wh.f")),
    ],
)
def test_same_layer_additions_survive_whiteout_in_both_orders(second_layer) -> None:
    case = _case(
        Layer((Entry("f", content="old"),)),
        Layer(second_layer),
    )
    tree = expected_for_case(case).tree
    assert set(tree) == {"f"}
    assert tree["f"].content == "new"


@pytest.mark.parametrize(
    "upper",
    [
        (Entry("d", kind="dir"), Entry("d/.wh..wh..opq"), Entry("d/new", content="n")),
        (Entry("d", kind="dir"), Entry("d/new", content="n"), Entry("d/.wh..wh..opq")),
    ],
)
def test_opaque_hides_lower_children_and_keeps_same_layer_children(upper) -> None:
    lower = (Entry("d", kind="dir"), Entry("d/old", content="old"))
    case = _case(Layer(lower), Layer(upper))
    tree = expected_for_case(case).tree
    assert set(tree) == {"d", "d/new"}
    assert tree["d/new"].content == "n"


def test_opaque_spec_example_marker_order_is_equivalent() -> None:
    before = expected_for_case(get_case("same-opq-spec-example-before")).tree
    after = expected_for_case(get_case("same-opq-spec-example-after")).tree
    assert before == after
    assert set(after) == {"a", "a/b", "a/b/c", "a/b/c/foo"}


def test_directory_whiteout_removes_subtree_and_type_flip_recreates() -> None:
    dir_to_file = _case(
        Layer((Entry("d", kind="dir"), Entry("d/x", content="x"), Entry("d/y", content="y"))),
        Layer((Entry(".wh.d"), Entry("d", content="now-a-file"))),
    )
    tree = expected_for_case(dir_to_file).tree
    assert set(tree) == {"d"}
    assert tree["d"].kind == "file"

    file_to_dir = _case(
        Layer((Entry("foo", content="old"),)),
        Layer((Entry(".wh.foo"), Entry("foo", kind="dir"), Entry("foo/x", content="x"))),
    )
    tree = expected_for_case(file_to_dir).tree
    assert set(tree) == {"foo", "foo/x"}
    assert tree["foo"].kind == "dir"


def test_whiteout_of_symlink_keeps_target() -> None:
    case = _case(
        Layer(
            (
                Entry("real", kind="dir"),
                Entry("real/target", content="t"),
                Entry("link", kind="symlink", linkname="real/target"),
            )
        ),
        Layer((Entry(".wh.link"),)),
    )
    tree = expected_for_case(case).tree
    assert set(tree) == {"real", "real/target"}
    assert tree["real/target"].content == "t"


@pytest.mark.parametrize("marker", [".wh.", "d/.wh.", "./.wh."])
def test_empty_basename_whiteout_is_error_outcome(marker: str) -> None:
    case = _case(
        Layer((Entry("d", kind="dir"), Entry("d/keep", content="k"))),
        Layer((Entry(marker),)),
    )
    exp = expected_for_case(case)
    assert exp.outcome == "error"
    assert ".wh." in (exp.error or "")


@pytest.mark.parametrize(
    "path,kind,directory,target",
    [
        (".wh..wh..opq", "opaque", "", None),
        ("a/.wh..wh..opq", "opaque", "a", None),
        (".wh.foo", "explicit", "", "foo"),
        ("a/.wh..env", "explicit", "a", "a/.env"),
        (".wh..hidden", "explicit", "", ".hidden"),
        (".wh.", "invalid", "", None),
        ("a/.wh.", "invalid", "a", None),
        ("wh.foo", None, "", None),
        ("file.wh.txt", None, "", None),
    ],
)
def test_classify_marker(path, kind, directory, target) -> None:
    marker = classify_marker(path)
    if kind is None:
        assert marker is None
    else:
        assert marker is not None
        assert (marker.kind, marker.directory, marker.target) == (kind, directory, target)


def test_whiteout_scoped_to_directory_and_dotslash_is_normalized() -> None:
    case = _case(
        Layer(
            (
                Entry("a", kind="dir"),
                Entry("a/x", content="ax"),
                Entry("b", kind="dir"),
                Entry("b/x", content="bx"),
            )
        ),
        Layer((Entry("./a/.wh.x"),)),
    )
    tree = expected_for_case(case).tree
    assert set(tree) == {"a", "b", "b/x"}
    assert tree["b/x"].content == "bx"


def test_opaque_then_explicit_whiteout_for_same_layer_file() -> None:
    tree = expected_for_case(get_case("same-opq-and-explicit-wh")).tree
    assert set(tree) == {"d", "d/y"}
    assert tree["d/y"].content == "y"


def test_opaque_whiteout_creates_missing_directory_in_oracle() -> None:
    tree = expected_for_case(get_case("edge-opq-missing-dir")).tree
    assert set(tree) == {"z", "newd"}
    assert tree["newd"].kind == "dir"


def test_oracle_rejects_marker_with_content_and_non_dir_parent_conflict() -> None:
    tree: dict = {}
    with pytest.raises(OracleError):
        apply_layer(tree, Layer((Entry(".wh.f", content="not-empty"),)))
    with pytest.raises(OracleError):
        # file a exists; trying to add a child under it is a conflict
        apply_layer(tree, Layer((Entry("a", content="x"),)))
        apply_layer(tree, Layer((Entry("a/b", content="y"),)))


def test_format_tree_renders_kinds() -> None:
    text = format_tree(expected_for_case(get_case("wh-symlink")).tree)
    assert "link" not in text  # removed
    assert "real/target = 't'" in text
