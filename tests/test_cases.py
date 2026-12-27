"""Tests for the checked-in vector corpus and its validation rules."""

from __future__ import annotations

from collections import Counter

import pytest

from whiteout_vectors.cases import case_counts, get_case, get_cases, validate_case
from whiteout_vectors.model import Case, Entry, Layer
from whiteout_vectors.oracle import expected_for_case
from whiteout_vectors.spec import CLAUSES, LABELS


def test_corpus_size_labels_and_unique_ids() -> None:
    cases = get_cases()
    assert len(cases) == 80
    assert len({c.id for c in cases}) == 80
    counts = case_counts()
    assert counts == {"total": 80, "MUST": 65, "SHOULD": 5, "unspecified": 10}
    assert all(c.label in LABELS for c in cases)


def test_every_case_has_known_clauses_rationale_and_consistent_expected_outcome() -> None:
    for case in get_cases():
        assert case.clauses, case.id
        assert all(clause in CLAUSES for clause in case.clauses), case.id
        assert case.rationale.strip(), case.id
        assert case.layers, case.id
        expected = expected_for_case(case)
        if case.expect_error:
            assert case.label == "SHOULD"
            assert expected.outcome == "error"
        else:
            assert expected.outcome == "tree", case.id


def test_should_cases_are_only_empty_basename_whiteouts() -> None:
    should = [c for c in get_cases() if c.label == "SHOULD"]
    assert len(should) == 5
    for case in should:
        assert case.expect_error
        assert case.clauses == ("WH_EMPTY",)
        basenames = {e.path.rstrip("/").rsplit("/", 1)[-1] for layer in case.layers for e in layer.entries}
        assert ".wh." in basenames


def test_required_categories_and_landmark_cases_exist() -> None:
    cases = get_cases()
    tags = Counter(tag for case in cases for tag in case.tags)
    for required in ("explicit", "opaque", "same-layer", "ordering", "multi-layer", "spec-example", "invalid", "edge"):
        assert tags[required] >= 1, required
    ids = {c.id for c in cases}
    for case_id in (
        "wh-spec-example",
        "same-opq-spec-example-before",
        "same-opq-spec-example-after",
        "same-file-then-wh",
        "opq-root",
        "multi-five-layers",
        "should-empty-wh-root",
        "fmt-zstd-layer",
    ):
        assert case_id in ids
    # The canonical marker-before-readd case is covered by wh-file-readd-modified.
    assert get_case("wh-file-readd-modified").layers[1].entries[0].path == ".wh.f"
    assert get_case("wh-file-readd-modified").layers[1].entries[1].path == "f"


def test_every_layer_avoids_duplicate_tar_paths() -> None:
    for case in get_cases():
        for layer in case.layers:
            paths = [e.path.rstrip("/") for e in layer.entries]
            assert len(paths) == len(set(paths)), (case.id, paths)


def test_validator_rejects_file_without_explicit_parent_dir_entry() -> None:
    bad = Case(
        id="bad-missing-dir",
        title="bad",
        label="MUST",
        clauses=("WH_BASENAME",),
        rationale="missing dir header",
        layers=(Layer((Entry("a/b", content="x"),)),),
    )
    with pytest.raises(ValueError, match="lacks an explicit directory entry"):
        validate_case(bad)


def test_validator_rejects_invalid_marker_without_expect_error_and_duplicate_paths() -> None:
    bad_marker = Case(
        id="bad-marker",
        title="bad",
        label="MUST",
        clauses=("WH_BASENAME",),
        rationale="invalid marker",
        layers=(Layer((Entry(".wh."),)),),
    )
    with pytest.raises(ValueError, match="invalid .wh."):
        validate_case(bad_marker)

    dup = Case(
        id="bad-dup",
        title="bad",
        label="MUST",
        clauses=("WH_BASENAME",),
        rationale="duplicate path",
        layers=(Layer((Entry("a", content="1"), Entry("a", content="2"))),),
    )
    with pytest.raises(ValueError, match="duplicate tar path"):
        validate_case(dup)


def test_zstd_cases_are_labelled_unspecified_media_observations() -> None:
    zstd = [c for c in get_cases() if "zstd" in c.tags]
    assert len(zstd) == 2
    assert all(c.label == "unspecified" for c in zstd)
    assert all(any(layer.compression == "zstd" for layer in c.layers) for c in zstd)
