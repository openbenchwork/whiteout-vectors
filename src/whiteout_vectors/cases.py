"""The whiteout-vectors case corpus.

Every case is a small OCI image (1-5 layers) plus its spec label, clauses, and
rationale.  Expected trees are always computed by :mod:`whiteout_vectors.oracle`;
nothing in this module hand-writes an expected tree.

Labels follow docs/methodology.md:
  MUST        explicit MUST/MUST NOT clause, definition, or worked example
  SHOULD      SHOULD recommendation (empty-basename ``.wh.`` must error)
  unspecified spec is silent/ambiguous; divergence is an observation
"""

from __future__ import annotations

from functools import lru_cache

from .model import Case, Entry, Layer, normalize_path
from .oracle import classify_marker, expected_for_case
from .spec import CLAUSES, LABELS

# Paths Docker injects into every container created from an image.  Vector
# cases must not use these names or the docker adapter's synthetic-entry
# filter would hide real vector entries.
DOCKER_SYNTHETIC = {
    ".dockerenv",
    "dev",
    "dev/console",
    "dev/pts",
    "dev/shm",
    "etc/hostname",
    "etc/hosts",
    "etc/resolv.conf",
    "etc/mtab",
    "proc",
    "sys",
}


def f(path: str, content: str | None = None) -> Entry:
    """Regular file entry; default content is unique per path."""
    return Entry(path, "file", content=("data:" + path) if content is None else content)


def d(path: str) -> Entry:
    return Entry(path, "dir")


def sym(path: str, target: str) -> Entry:
    return Entry(path, "symlink", linkname=target)


def wh(target_path: str) -> Entry:
    """Explicit whiteout marker for ``target_path`` (same directory, basename prefixed)."""
    if "/" in target_path:
        directory, base = target_path.rsplit("/", 1)
        path = directory + "/.wh." + base
    else:
        path = ".wh." + target_path
    return Entry(path, "file", content="")


def opq(directory: str = "") -> Entry:
    """Opaque whiteout marker inside ``directory`` ('' means the root)."""
    if directory == "":
        return Entry(".wh..wh..opq", "file", content="")
    if directory.endswith("/"):
        return Entry(directory + ".wh..wh..opq", "file", content="")
    return Entry(directory + "/.wh..wh..opq", "file", content="")


def L(*entries: Entry, compression: str = "gzip") -> Layer:  # noqa: N802
    return Layer(tuple(entries), compression=compression)  # type: ignore[arg-type]


CASES: list[Case] = [
    # ------------------------------------------------------------------ A. explicit whiteouts
    Case(
        id="wh-file-root",
        title="whiteout removes a root-level file and hides itself",
        label="MUST",
        clauses=("WH_BASENAME", "WH_HIDDEN"),
        rationale=".wh.file1 removes lower file1; the marker is not in the resulting tree.",
        layers=(
            L(f("file1", "one"), f("keep", "k")),
            L(wh("file1")),
        ),
        tags=("explicit", "basic"),
    ),
    Case(
        id="wh-file-subdir",
        title="whiteout in a subdirectory removes only its sibling",
        label="MUST",
        clauses=("WH_FILENAME", "WH_HIDDEN"),
        rationale="a/.wh.file2 deletes a/file2 only; a/keep and b/other survive.",
        layers=(
            L(d("a"), f("a/file2", "two"), f("a/keep", "k"), d("b"), f("b/other", "o")),
            L(wh("a/file2")),
        ),
        tags=("explicit", "basic"),
    ),
    Case(
        id="wh-spec-example",
        title="spec worked example: delete file1, a/file2, b/ and add file4",
        label="MUST",
        clauses=("WH_BASENAME", "WH_HIDDEN"),
        rationale=(
            "Worked example from layer.md L254-273, with a child inside b/ so directory removal is exercised too."
        ),
        layers=(
            L(f("file1", "one"), d("a"), f("a/file2", "two"), d("b"), f("b/child", "c"), d("c"), f("c/file3", "three")),
            L(wh("file1"), wh("a/file2"), wh("b"), f("file4", "four")),
        ),
        tags=("explicit", "spec-example"),
    ),
    Case(
        id="wh-dir-tree",
        title="whiteout of a directory removes its whole subtree",
        label="MUST",
        clauses=("WH_BASENAME", "WH_LOWER_ONLY"),
        rationale=".wh.d removes d/ and every descendant; an unrelated addition remains.",
        layers=(
            L(d("d"), f("d/x", "x"), d("d/sub"), f("d/sub/y", "y"), f("new", "n")),
            L(wh("d")),
        ),
        tags=("explicit", "directory"),
    ),
    Case(
        id="wh-empty-dir",
        title="whiteout removes an empty lower directory",
        label="MUST",
        clauses=("WH_BASENAME", "WH_LOWER_ONLY"),
        rationale=".wh.empty deletes the directory entry even when it has no children.",
        layers=(
            L(d("empty"), f("keep", "k")),
            L(wh("empty")),
        ),
        tags=("explicit", "directory"),
    ),
    Case(
        id="wh-dir-to-file",
        title="whiteout directory then recreate the same name as a file",
        label="MUST",
        clauses=("WH_SAME_LAYER", "APPLY_EXISTING"),
        rationale=".wh.d deletes lower d/; the same layer then adds regular file d.",
        layers=(
            L(d("d"), f("d/x", "x"), f("d/y", "y")),
            L(wh("d"), f("d", "now-a-file")),
        ),
        tags=("explicit", "replace"),
    ),
    Case(
        id="wh-file-to-dir",
        title="whiteout a file then recreate the same name as a directory",
        label="MUST",
        clauses=("WH_SAME_LAYER", "APPLY_EXISTING"),
        rationale=".wh.foo deletes lower foo; foo/ and foo/x from the same layer survive.",
        layers=(
            L(f("foo", "old-file")),
            L(wh("foo"), d("foo"), f("foo/x", "child")),
        ),
        tags=("explicit", "replace"),
    ),
    Case(
        id="wh-file-readd-modified",
        title="whiteout then re-add a file with new content",
        label="MUST",
        clauses=("WH_SAME_LAYER", "WH_LOWER_ONLY"),
        rationale="Lower f is replaced by the same-layer f; content must be the new value.",
        layers=(
            L(f("f", "old")),
            L(wh("f"), f("f", "new")),
        ),
        tags=("explicit", "same-layer", "content"),
    ),
    Case(
        id="wh-dir-recreated-tree",
        title="whiteout a directory then recreate it with a new subtree",
        label="MUST",
        clauses=("WH_SAME_LAYER", "APPLY_EXISTING"),
        rationale=".wh.d drops d/old/x; the same layer rebuilds d/new/y.",
        layers=(
            L(d("d"), d("d/old"), f("d/old/x", "x")),
            L(wh("d"), d("d"), d("d/new"), f("d/new/y", "y")),
        ),
        tags=("explicit", "replace"),
    ),
    Case(
        id="wh-symlink",
        title="whiteout removes a symlink without touching its target",
        label="MUST",
        clauses=("ENTRY_TYPES", "WH_FILENAME"),
        rationale="Symlinks are entries; .wh.link removes the link and leaves real/target.",
        layers=(
            L(d("real"), f("real/target", "t"), sym("link", "real/target")),
            L(wh("link")),
        ),
        tags=("explicit", "symlink"),
    ),
    Case(
        id="wh-symlink-to-dir",
        title="whiteout of a symlink to a directory leaves the directory",
        label="MUST",
        clauses=("ENTRY_TYPES", "WH_LOWER_ONLY"),
        rationale="The named path is a symlink, so only the link is removed; dir/f stays.",
        layers=(
            L(d("dir"), f("dir/f", "f"), sym("dlink", "dir")),
            L(wh("dlink")),
        ),
        tags=("explicit", "symlink"),
    ),
    Case(
        id="wh-hidden-dotfile",
        title="whiteout of a hidden file (.wh..env targets .env)",
        label="MUST",
        clauses=("WH_FILENAME", "WH_BASENAME"),
        rationale="After stripping the .wh. prefix the target basename is .env.",
        layers=(
            L(f(".env", "secret"), f("visible", "v")),
            L(wh(".env")),
        ),
        tags=("explicit", "naming"),
    ),
    Case(
        id="wh-multi-dot-names",
        title="whiteout targets beginning with dots and containing dots",
        label="MUST",
        clauses=("WH_FILENAME",),
        rationale=".wh...data targets ..data; .wh..config.bak targets .config.bak; .wh.a.b.c targets a.b.c.",
        layers=(
            L(f("..data", "d"), f(".config.bak", "c"), f("a.b.c", "x"), f("keep", "k")),
            L(wh("..data"), wh(".config.bak"), wh("a.b.c")),
        ),
        tags=("explicit", "naming"),
    ),
    Case(
        id="wh-spaces-unicode",
        title="whiteout names with spaces and non-ASCII characters",
        label="MUST",
        clauses=("WH_FILENAME",),
        rationale="The basename after .wh. may contain spaces and UTF-8 characters.",
        layers=(
            L(f("a file with spaces", "s"), f("café.txt", "c"), f("keep", "k")),
            L(wh("a file with spaces"), wh("café.txt")),
        ),
        tags=("explicit", "naming"),
    ),
    Case(
        id="wh-hidden-in-subdir",
        title="whiteout of a dotfile inside a subdirectory",
        label="MUST",
        clauses=("WH_FILENAME", "WH_LOWER_ONLY"),
        rationale="d/.wh..hidden removes d/.hidden; the containing directory d remains.",
        layers=(
            L(d("d"), f("d/.hidden", "h"), f("d/keep", "k")),
            L(wh("d/.hidden")),
        ),
        tags=("explicit", "naming"),
    ),
    Case(
        id="wh-only-marker-layer",
        title="layer containing only whiteouts empties the tree",
        label="MUST",
        clauses=("WH_HIDDEN", "WH_BASENAME"),
        rationale="A deletion-only layer leaves no entries and no markers visible.",
        layers=(
            L(f("x", "x"), d("y"), f("y/z", "z")),
            L(wh("x"), wh("y")),
        ),
        tags=("explicit", "basic"),
    ),
    Case(
        id="wh-multiple-same-dir",
        title="several explicit whiteouts in one directory",
        label="MUST",
        clauses=("WH_BASENAME", "WH_HIDDEN"),
        rationale="Three siblings are removed; d/keep remains and no .wh. entries leak.",
        layers=(
            L(d("d"), f("d/a", "a"), f("d/b", "b"), f("d/c", "c"), f("d/keep", "k")),
            L(wh("d/a"), wh("d/b"), wh("d/c")),
        ),
        tags=("explicit", "basic"),
    ),
    Case(
        id="wh-subdir-scope-only",
        title="whiteout is scoped to the directory holding the marker",
        label="MUST",
        clauses=("WH_FILENAME",),
        rationale="a/.wh.x must not remove b/x.",
        layers=(
            L(d("a"), f("a/x", "ax"), d("b"), f("b/x", "bx")),
            L(wh("a/x")),
        ),
        tags=("explicit", "scope"),
    ),
    Case(
        id="wh-nonmarker-names",
        title="names that merely contain .wh. are ordinary files",
        label="MUST",
        clauses=("WH_FILENAME", "WH_NOT_CREATE"),
        rationale="Only basenames starting with .wh. are markers; wh.foo, file.wh.txt, .hidden, ..wh.foo are not.",
        layers=(
            L(f("wh.foo", "1"), f("file.wh.txt", "2"), f(".hidden", "3"), f("..wh.foo", "4")),
            L(f("plain", "5")),
        ),
        tags=("explicit", "naming"),
    ),
    Case(
        id="wh-dot-slash-spec-style",
        title="./-prefixed entries (spec example path style) with whiteouts",
        label="MUST",
        clauses=("WH_BASENAME", "WH_HIDDEN"),
        rationale="layer.md examples use ./file paths; ./.wh.file1 and ./a/.wh.file2 must work.",
        layers=(
            L(f("./file1", "one"), d("./a"), f("./a/file2", "two")),
            L(wh("./file1"), wh("./a/file2")),
        ),
        tags=("explicit", "format"),
    ),
    Case(
        id="wh-keep-parent-dir",
        title="whiteout of a directory's only child keeps the directory",
        label="MUST",
        clauses=("WH_FILENAME", "WH_LOWER_ONLY"),
        rationale="d/.wh.x removes d/x; nothing deletes the existing directory d.",
        layers=(
            L(d("d"), f("d/x", "x")),
            L(wh("d/x")),
        ),
        tags=("explicit", "directory"),
    ),
    Case(
        id="wh-unlisted-descendants",
        title="whiteout of a directory removes deep descendants without markers for each",
        label="MUST",
        clauses=("WH_BASENAME", "WH_LOWER_ONLY"),
        rationale="One .wh.d removes d/ and all nested children.",
        layers=(
            L(d("d"), d("d/sub"), d("d/sub/deep"), f("d/sub/deep/f", "f"), f("d/sub/s", "s")),
            L(wh("d")),
        ),
        tags=("explicit", "directory"),
    ),
    # ------------------------------------------------------------------ B. same-layer rules
    Case(
        id="same-file-then-wh",
        title="file added before its whiteout in the same layer is not hidden",
        label="MUST",
        clauses=("WH_SAME_LAYER", "WH_ORDER_SHOULD"),
        rationale=(
            "Same-layer files can only be hidden by subsequent layers. Tar order violates the "
            "SHOULD generation guidance, but the expected tree still keeps f (new content)."
        ),
        layers=(
            L(f("f", "old")),
            L(f("f", "new"), wh("f")),
        ),
        tags=("same-layer", "ordering"),
    ),
    Case(
        id="same-dir-then-wh",
        title="recreated directory before its whiteout in the same layer is kept",
        label="MUST",
        clauses=("WH_SAME_LAYER", "WH_ORDER_SHOULD"),
        rationale="d/y is in the same layer as .wh.d and must not be hidden.",
        layers=(
            L(d("d"), f("d/x", "x")),
            L(d("d"), f("d/y", "y"), wh("d")),
        ),
        tags=("same-layer", "ordering"),
    ),
    Case(
        id="same-wh-then-symlink",
        title="whiteout then recreate the path as a symlink",
        label="MUST",
        clauses=("WH_SAME_LAYER", "APPLY_EXISTING"),
        rationale="Lower p is replaced by symlink p -> t in the same layer.",
        layers=(
            L(f("p", "old"), f("t", "target")),
            L(wh("p"), sym("p", "t")),
        ),
        tags=("same-layer", "replace", "symlink"),
    ),
    Case(
        id="same-file-other-dir",
        title="whiteout in one directory does not affect a same-layer file in another",
        label="MUST",
        clauses=("WH_SAME_LAYER", "WH_FILENAME"),
        rationale="a/f is removed; b/f re-added with new content is kept.",
        layers=(
            L(d("a"), f("a/f", "a-old"), d("b"), f("b/f", "b-old")),
            L(wh("a/f"), f("b/f", "b-new")),
        ),
        tags=("same-layer", "scope"),
    ),
    Case(
        id="same-file-then-wh-nonexistent",
        title="same-layer addition followed by whiteout for a path absent from lower layers",
        label="MUST",
        clauses=("WH_SAME_LAYER", "WH_ORDER_SHOULD"),
        rationale="No lower newfile exists; .wh.newfile must not delete the same-layer newfile.",
        layers=(
            L(f("keep", "k")),
            L(f("newfile", "fresh"), wh("newfile")),
        ),
        tags=("same-layer", "ordering"),
    ),
    Case(
        id="same-opq-then-child",
        title="opaque whiteout before a same-layer child",
        label="MUST",
        clauses=("OPQ_DEF", "WH_SAME_LAYER"),
        rationale="d/old is hidden; same-layer d/new remains.",
        layers=(
            L(d("d"), f("d/old", "old")),
            L(d("d"), opq("d"), f("d/new", "n")),
        ),
        tags=("same-layer", "opaque", "ordering"),
    ),
    Case(
        id="same-opq-after-child",
        title="opaque whiteout after a same-layer child is still applied first",
        label="MUST",
        clauses=("OPQ_ORDER", "WH_SAME_LAYER"),
        rationale="Spec L336: opaque marker applies before creating same-layer entries regardless of tar order.",
        layers=(
            L(d("d"), f("d/old", "old")),
            L(d("d"), f("d/new", "n"), opq("d")),
        ),
        tags=("same-layer", "opaque", "ordering"),
    ),
    Case(
        id="same-opq-spec-example-before",
        title="spec opaque example with marker before the recreated subtree",
        label="MUST",
        clauses=("OPQ_ORDER", "OPQ_ALL"),
        rationale="a/b/c/bar is gone; a/b/c/foo is present.",
        layers=(
            L(d("a"), d("a/b"), d("a/b/c"), f("a/b/c/bar", "bar")),
            L(d("a"), opq("a"), d("a/b"), d("a/b/c"), f("a/b/c/foo", "foo")),
        ),
        tags=("same-layer", "opaque", "spec-example"),
    ),
    Case(
        id="same-opq-spec-example-after",
        title="spec opaque example with marker after the recreated subtree (exact spec tar order)",
        label="MUST",
        clauses=("OPQ_ORDER", "OPQ_ALL"),
        rationale=(
            "Verbatim equivalent layer from layer.md L338-345: a/, a/b/, a/b/c/, a/b/c/foo, "
            "a/.wh..wh..opq must produce the same tree as the marker-first layer."
        ),
        layers=(
            L(d("a"), d("a/b"), d("a/b/c"), f("a/b/c/bar", "bar")),
            L(d("a"), d("a/b"), d("a/b/c"), f("a/b/c/foo", "foo"), opq("a")),
        ),
        tags=("same-layer", "opaque", "spec-example", "ordering"),
    ),
    Case(
        id="same-opq-file-at-level",
        title="opaque whiteout with a same-layer file directly in the directory and marker last",
        label="MUST",
        clauses=("OPQ_ORDER", "WH_SAME_LAYER"),
        rationale="Lower d/old/ and d/oldfile are hidden; same-layer d/newfile stays.",
        layers=(
            L(d("d"), d("d/old"), f("d/old/x", "x"), f("d/oldfile", "of")),
            L(d("d"), f("d/newfile", "n"), opq("d")),
        ),
        tags=("same-layer", "opaque", "ordering"),
    ),
    Case(
        id="same-opq-and-explicit-wh",
        title="opaque and explicit whiteout for a same-layer file in one layer",
        label="MUST",
        clauses=("WH_SAME_LAYER", "OPQ_ORDER", "WH_LOWER_ONLY"),
        rationale="Explicit .wh.y applies to lower layers only; same-layer d/y must remain.",
        layers=(
            L(d("d"), f("d/x", "x")),
            L(d("d"), opq("d"), f("d/y", "y"), wh("d/y")),
        ),
        tags=("same-layer", "opaque", "ordering"),
    ),
    Case(
        id="same-explicit-wh-then-opq-after",
        title="explicit whiteout, same-layer file, then opaque whiteout",
        label="MUST",
        clauses=("WH_SAME_LAYER", "OPQ_ORDER"),
        rationale="d/y is added in the same layer as both markers and is never hidden.",
        layers=(
            L(d("d"), f("d/x", "x")),
            L(d("d"), wh("d/y"), f("d/y", "y"), opq("d")),
        ),
        tags=("same-layer", "opaque", "ordering"),
    ),
    Case(
        id="same-file-replaces-dir",
        title="whiteout of a directory then a file at the same path",
        label="MUST",
        clauses=("APPLY_EXISTING", "WH_SAME_LAYER"),
        rationale="d/ and descendants are removed; d becomes a regular file; other is added.",
        layers=(
            L(d("d"), f("d/x", "x"), d("d/sub"), f("d/sub/y", "y")),
            L(wh("d"), f("d", "file-now"), f("other", "o")),
        ),
        tags=("same-layer", "replace"),
    ),
    Case(
        id="same-opq-no-lower",
        title="opaque whiteout in a new directory with same-layer children",
        label="MUST",
        clauses=("OPQ_DEF", "WH_SAME_LAYER"),
        rationale="newd did not exist lower; explicit newd/ plus opaque plus newd/f leaves newd/f.",
        layers=(
            L(f("z", "z")),
            L(d("newd"), opq("newd"), f("newd/f", "f")),
        ),
        tags=("same-layer", "opaque"),
    ),
    Case(
        id="same-opq-keeps-subdir",
        title="opaque whiteout then new subdirectory in the same layer",
        label="MUST",
        clauses=("OPQ_ORDER", "OPQ_DEF"),
        rationale="Lower d/old is hidden; same-layer d/sub/file is kept.",
        layers=(
            L(d("d"), f("d/old", "old")),
            L(d("d"), opq("d"), d("d/sub"), f("d/sub/file", "f")),
        ),
        tags=("same-layer", "opaque"),
    ),
    Case(
        id="same-mixed-two-files",
        title="two files readded in one layer, each with its own whiteout ordering",
        label="MUST",
        clauses=("WH_SAME_LAYER", "WH_ORDER_SHOULD"),
        rationale="a: .wh.a then a-new; b: b-new then .wh.b. Both same-layer files survive.",
        layers=(
            L(f("a", "a-old"), f("b", "b-old")),
            L(wh("a"), f("a", "a-new"), f("b", "b-new"), wh("b")),
        ),
        tags=("same-layer", "ordering"),
    ),
    # ------------------------------------------------------------------ C. opaque whiteouts
    Case(
        id="opq-basic",
        title="opaque whiteout empties a directory but keeps unrelated paths",
        label="MUST",
        clauses=("OPQ_DEF", "OPQ_ALL", "WH_HIDDEN"),
        rationale="bin/ and bin/.wh..wh..opq hide bin's lower children recursively; etc/config stays.",
        layers=(
            L(
                d("etc"),
                f("etc/config", "c"),
                d("bin"),
                f("bin/my-app-binary", "b"),
                f("bin/my-app-tools", "t"),
                d("bin/tools"),
                f("bin/tools/tool-one", "1"),
            ),
            L(d("bin"), opq("bin")),
        ),
        tags=("opaque", "spec-example"),
    ),
    Case(
        id="opq-explicit-equivalent",
        title="opaque whiteout and per-child explicit whiteouts produce the same tree",
        label="MUST",
        clauses=("OPQ_EQUIV", "WH_BASENAME"),
        rationale="Spec states explicit markers for each child are equivalent to one opaque marker.",
        layers=(
            L(
                d("etc"),
                f("etc/config", "c"),
                d("bin"),
                f("bin/my-app-binary", "b"),
                f("bin/my-app-tools", "t"),
                d("bin/tools"),
                f("bin/tools/tool-one", "1"),
            ),
            L(d("bin"), wh("bin/my-app-binary"), wh("bin/my-app-tools"), wh("bin/tools")),
        ),
        tags=("opaque", "spec-example"),
    ),
    Case(
        id="opq-recreate-children",
        title="opaque whiteout then recreate children with the same and new names",
        label="MUST",
        clauses=("OPQ_ORDER", "OPQ_DEF"),
        rationale="Lower bin/a and bin/sub/b are hidden; same-layer new names survive.",
        layers=(
            L(d("bin"), f("bin/a", "a"), d("bin/sub"), f("bin/sub/b", "b")),
            L(d("bin"), opq("bin"), f("bin/new", "n"), d("bin/newsub"), f("bin/newsub/c", "c")),
        ),
        tags=("opaque", "same-layer"),
    ),
    Case(
        id="opq-subdir-scope",
        title="opaque whiteout hides only children of its own directory",
        label="MUST",
        clauses=("OPQ_DEF",),
        rationale="a/b is hidden; a/c, a/keep and z are untouched.",
        layers=(
            L(d("a"), d("a/b"), f("a/b/x", "x"), d("a/c"), f("a/c/y", "y"), f("a/keep", "k"), f("z", "z")),
            L(d("a/b"), opq("a/b"), f("a/b/new", "n")),
        ),
        tags=("opaque", "scope"),
    ),
    Case(
        id="opq-root",
        title="opaque whiteout at the layer root hides all lower root children",
        label="MUST",
        clauses=("OPQ_DEF", "OPQ_ALL"),
        rationale="A root-level .wh..wh..opq hides every lower subtree; same-layer fresh is kept.",
        layers=(
            L(d("a"), f("a/x", "x"), d("b"), f("b/y", "y"), f("top", "t")),
            L(opq(""), f("fresh", "f")),
        ),
        tags=("opaque", "root"),
    ),
    Case(
        id="opq-root-recreate",
        title="root opaque whiteout then recreate one subtree",
        label="MUST",
        clauses=("OPQ_ORDER", "OPQ_ALL"),
        rationale="All lower entries are hidden; a/new from the same layer remains.",
        layers=(
            L(d("a"), f("a/x", "x"), d("b"), f("b/y", "y")),
            L(opq(""), d("a"), f("a/new", "n")),
        ),
        tags=("opaque", "root"),
    ),
    Case(
        id="opq-empty-dir-kept",
        title="opaque whiteout keeps existing directories as empty directories",
        label="MUST",
        clauses=("OPQ_DEF", "OPQ_ALL"),
        rationale="a/b/.wh..wh..opq removes descendants of a/b; a/ and a/b/ remain.",
        layers=(
            L(d("a"), d("a/b"), d("a/b/c"), f("a/b/c/x", "x")),
            L(d("a"), d("a/b"), opq("a/b")),
        ),
        tags=("opaque", "directory"),
    ),
    Case(
        id="opq-marker-hidden-only",
        title="layer containing only an opaque marker leaves the directory empty",
        label="MUST",
        clauses=("WH_HIDDEN", "OPQ_DEF"),
        rationale="d/x is hidden; d/ remains; the marker itself is not visible.",
        layers=(
            L(d("d"), f("d/x", "x")),
            L(d("d"), opq("d")),
        ),
        tags=("opaque", "directory"),
    ),
    Case(
        id="opq-deep-descendants",
        title="opaque whiteout removes deep descendants and same-layer subdir stays",
        label="MUST",
        clauses=("OPQ_ALL", "OPQ_ORDER"),
        rationale="d/l1/l2/l3/f disappears; upper d/l1 is recreated as an empty directory.",
        layers=(
            L(d("d"), d("d/l1"), d("d/l1/l2"), d("d/l1/l2/l3"), f("d/l1/l2/l3/f", "f"), f("d/other", "o")),
            L(d("d"), opq("d"), d("d/l1")),
        ),
        tags=("opaque", "directory"),
    ),
    Case(
        id="opq-lower-subdir-recreated",
        title="opaque whiteout then recreate a same-named lower subdirectory",
        label="MUST",
        clauses=("OPQ_ORDER", "OPQ_DEF"),
        rationale="d/sub/x is hidden; same-layer d/sub/y replaces it.",
        layers=(
            L(d("d"), d("d/sub"), f("d/sub/x", "x")),
            L(d("d"), opq("d"), d("d/sub"), f("d/sub/y", "y")),
        ),
        tags=("opaque", "same-layer"),
    ),
    Case(
        id="opq-dots-dir",
        title="opaque whiteout inside directory names containing dots",
        label="MUST",
        clauses=("OPQ_DEF",),
        rationale="a.b/c.d is treated literally; a.b/keep survives.",
        layers=(
            L(d("a.b"), d("a.b/c.d"), f("a.b/c.d/x", "x"), f("a.b/keep", "k")),
            L(d("a.b/c.d"), opq("a.b/c.d")),
        ),
        tags=("opaque", "naming"),
    ),
    Case(
        id="opq-symlink-child",
        title="opaque whiteout hides a lower symlink child without touching its target",
        label="MUST",
        clauses=("OPQ_ALL", "ENTRY_TYPES"),
        rationale="d/sym is hidden with the other lower children; real/f remains.",
        layers=(
            L(d("d"), d("real"), f("real/f", "f"), sym("d/sym", "../real/f"), f("d/keep", "k")),
            L(d("d"), opq("d"), f("d/new", "n")),
        ),
        tags=("opaque", "symlink"),
    ),
    # ------------------------------------------------------------------ D. multi-layer overlays
    Case(
        id="multi-delete-readd-delete",
        title="four layers: add, whiteout, re-add, whiteout",
        label="MUST",
        clauses=("WH_LOWER_ONLY", "WH_SAME_LAYER"),
        rationale="Each layer applies to layers below it; final tree is empty.",
        layers=(
            L(f("f", "v1")),
            L(wh("f")),
            L(f("f", "v2")),
            L(wh("f")),
        ),
        tags=("multi-layer",),
    ),
    Case(
        id="multi-opq-readd-deep",
        title="four layers: opaque, recreate, remove, add under recreated subdir",
        label="MUST",
        clauses=("OPQ_DEF", "WH_LOWER_ONLY"),
        rationale="L1 leaves a/new; L2 removes it and creates a/sub/; L3 adds a/sub/z.",
        layers=(
            L(d("a"), f("a/x", "x"), d("a/sub"), f("a/sub/y", "y")),
            L(d("a"), opq("a"), f("a/new", "n")),
            L(wh("a/new"), d("a/sub")),
            L(f("a/sub/z", "z")),
        ),
        tags=("multi-layer", "opaque"),
    ),
    Case(
        id="multi-explicit-then-opq",
        title="three layers: explicit whiteout, then opaque whiteout and new file",
        label="MUST",
        clauses=("WH_LOWER_ONLY", "OPQ_DEF"),
        rationale="L1 removes a/x; L2 clears a (a/y gone) and adds a/q; b/z stays.",
        layers=(
            L(d("a"), f("a/x", "x"), f("a/y", "y"), d("b"), f("b/z", "z")),
            L(wh("a/x")),
            L(d("a"), opq("a"), f("a/q", "q")),
        ),
        tags=("multi-layer", "opaque"),
    ),
    Case(
        id="multi-opq-then-child-whiteout",
        title="three layers: opaque recreate, then whiteout one recreated child",
        label="MUST",
        clauses=("OPQ_DEF", "WH_LOWER_ONLY"),
        rationale="L1 replaces d/a and d/b; L2 removes d/a, leaving d/b (new content).",
        layers=(
            L(d("d"), f("d/a", "old-a"), f("d/b", "old-b")),
            L(d("d"), opq("d"), f("d/a", "new-a"), f("d/b", "new-b")),
            L(wh("d/a")),
        ),
        tags=("multi-layer", "opaque", "content"),
    ),
    Case(
        id="multi-type-flip",
        title="four layers flipping one path file -> dir -> file -> dir",
        label="MUST",
        clauses=("APPLY_EXISTING", "WH_LOWER_ONLY"),
        rationale="Type changes remove the old path before recreating it; final p/ contains y.",
        layers=(
            L(f("p", "file-v1")),
            L(wh("p"), d("p"), f("p/x", "x")),
            L(wh("p"), f("p", "file-v2")),
            L(wh("p"), d("p"), f("p/y", "y")),
        ),
        tags=("multi-layer", "replace"),
    ),
    Case(
        id="multi-nested-parent-deleted",
        title="three layers: opaque recreated subdir, then delete and recreate parent",
        label="MUST",
        clauses=("OPQ_DEF", "WH_BASENAME"),
        rationale="a/keep stays; a/b/new is replaced by a/b/final.",
        layers=(
            L(d("a"), f("a/keep", "k"), d("a/b"), d("a/b/c"), f("a/b/c/f", "f")),
            L(d("a/b"), opq("a/b"), f("a/b/new", "n")),
            L(wh("a/b"), d("a/b"), f("a/b/final", "final")),
        ),
        tags=("multi-layer", "opaque"),
    ),
    Case(
        id="multi-sibling-whiteouts",
        title="successive layers remove one sibling each",
        label="MUST",
        clauses=("WH_LOWER_ONLY", "WH_HIDDEN"),
        rationale="L1 removes a, L2 removes b, L3 removes c; only empty d/ remains.",
        layers=(
            L(d("d"), f("d/a", "a"), f("d/b", "b"), f("d/c", "c")),
            L(wh("d/a")),
            L(wh("d/b")),
            L(wh("d/c")),
        ),
        tags=("multi-layer",),
    ),
    Case(
        id="multi-combined-same-layer",
        title="four layers mixing same-layer ordering and later whiteouts",
        label="MUST",
        clauses=("WH_SAME_LAYER", "WH_LOWER_ONLY", "WH_ORDER_SHOULD"),
        rationale="L1 keeps v1 (file before marker); L2 keeps v2 (marker before file); L3 deletes f.",
        layers=(
            L(f("f", "v0")),
            L(f("f", "v1"), wh("f")),
            L(wh("f"), f("f", "v2")),
            L(wh("f")),
        ),
        tags=("multi-layer", "same-layer", "ordering"),
    ),
    Case(
        id="multi-root-opq-mid",
        title="root opaque whiteout in a middle layer, then add new subtree",
        label="MUST",
        clauses=("OPQ_DEF", "OPQ_ORDER"),
        rationale="L1 clears everything and adds a/new; L2 adds b/z.",
        layers=(
            L(d("a"), f("a/x", "x"), d("b"), f("b/y", "y")),
            L(opq(""), d("a"), f("a/new", "n")),
            L(d("b"), f("b/z", "z")),
        ),
        tags=("multi-layer", "opaque", "root"),
    ),
    Case(
        id="multi-five-layers",
        title="five-layer integration overlay with explicit and opaque whiteouts",
        label="MUST",
        clauses=("WH_BASENAME", "OPQ_DEF", "WH_SAME_LAYER"),
        rationale="Exercises removals, opaque clears, same-layer re-adds and content replacement together.",
        layers=(
            L(
                f("keep", "k"),
                d("a"),
                f("a/x", "x"),
                f("a/y", "y"),
                d("b"),
                f("b/p", "p"),
                f("b/q", "q"),
                d("c"),
                f("c/r", "r"),
            ),
            L(wh("keep"), wh("a/x"), d("b"), opq("b"), f("b/new", "bn")),
            L(f("a/y", "y2"), wh("c")),
            L(d("a"), opq("a"), f("a/z", "z1")),
            L(wh("b/new"), f("b/newer", "bn2"), f("a/z2", "z2")),
        ),
        tags=("multi-layer", "opaque", "integration"),
    ),
    Case(
        id="multi-symlink-dir-replaced",
        title="replace a lower symlink with a real directory after whiteout",
        label="MUST",
        clauses=("APPLY_EXISTING", "WH_SAME_LAYER"),
        rationale="link becomes a directory containing g; lower d/f is untouched.",
        layers=(
            L(d("d"), f("d/f", "f"), sym("link", "d")),
            L(wh("link"), d("link"), f("link/g", "g")),
        ),
        tags=("multi-layer", "symlink", "replace"),
    ),
    Case(
        id="multi-opq-content-change",
        title="opaque whiteout then recreate identical paths with new content",
        label="MUST",
        clauses=("OPQ_ORDER", "WH_SAME_LAYER"),
        rationale="Same-layer files replace lower contents; content oracle checks digests.",
        layers=(
            L(d("d"), f("d/f", "one"), d("d/sub"), f("d/sub/g", "g-old")),
            L(d("d"), opq("d"), f("d/f", "two"), d("d/sub"), f("d/sub/g", "g-new")),
        ),
        tags=("opaque", "content"),
    ),
    # ------------------------------------------------------------------ E. media/format variants
    Case(
        id="fmt-dot-slash-opq",
        title="./-prefixed opaque whiteout and recreation",
        label="MUST",
        clauses=("OPQ_DEF", "OPQ_ORDER"),
        rationale="./a/.wh..wh..opq hides ./a/x and ./a/y; ./a/new stays.",
        layers=(
            L(d("./a"), f("./a/x", "x"), f("./a/y", "y")),
            L(d("./a"), opq("./a"), f("./a/new", "n")),
        ),
        tags=("format", "opaque"),
    ),
    Case(
        id="fmt-uncompressed-layer",
        title="uncompressed layer media type carrying a whiteout",
        label="MUST",
        clauses=("LAYER_MEDIA", "WH_BASENAME"),
        rationale="application/vnd.oci.image.layer.v1.tar layer with .wh.f removes f.",
        layers=(
            L(f("f", "old"), f("keep", "k")),
            L(wh("f"), compression="none"),
        ),
        tags=("format",),
    ),
    Case(
        id="fmt-mixed-plain-gzip-opq",
        title="mixed uncompressed and gzip layers with opaque whiteout",
        label="MUST",
        clauses=("LAYER_MEDIA", "OPQ_DEF"),
        rationale="L0 plain tar, L1 gzip opaque, L2 plain whiteout; final d/ is empty.",
        layers=(
            L(d("d"), f("d/a", "a"), f("d/b", "b"), compression="none"),
            L(d("d"), opq("d"), f("d/c", "c")),
            L(wh("d/c"), compression="none"),
        ),
        tags=("format", "opaque"),
    ),
    Case(
        id="fmt-zstd-layer",
        title="zstd-compressed layer carrying a whiteout (media-type support observation)",
        label="unspecified",
        clauses=("LAYER_MEDIA", "WH_BASENAME"),
        rationale=(
            "layer.md defines the +zstd layer media type but does not say every unpacker must "
            "support it; a tool that rejects the image is recorded as an observation, not a "
            "whiteout-spec violation."
        ),
        layers=(
            L(f("f", "old"), f("keep", "k")),
            L(wh("f"), compression="zstd"),
        ),
        tags=("format", "zstd"),
    ),
    Case(
        id="fmt-zstd-opq",
        title="zstd-compressed opaque whiteout layer (media-type support observation)",
        label="unspecified",
        clauses=("LAYER_MEDIA", "OPQ_DEF"),
        rationale="Same caveat as fmt-zstd-layer; whiteout result would be d/new.",
        layers=(
            L(d("d"), f("d/a", "a")),
            L(d("d"), opq("d"), f("d/new", "n"), compression="zstd"),
        ),
        tags=("format", "zstd", "opaque"),
    ),
    # ------------------------------------------------------------------ F. unspecified interactions
    Case(
        id="edge-wh-nonexistent",
        title="whiteout of a path that exists in no lower layer",
        label="unspecified",
        clauses=("UNSPECIFIED",),
        rationale="Spec does not state error handling for deleting a missing path; oracle expects a no-op.",
        layers=(
            L(f("keep", "k")),
            L(wh("ghost")),
        ),
        tags=("edge",),
    ),
    Case(
        id="edge-wh-implicit-newdir",
        title="whiteout of a missing target under an implicit new directory",
        label="unspecified",
        clauses=("UNSPECIFIED",),
        rationale=(
            "No newd/ entry exists. Oracle treats an explicit whiteout as removal-only (no newd/). "
            "Tools that extract the parent directory will differ."
        ),
        layers=(
            L(f("keep", "k")),
            L(wh("newd/ghost")),
        ),
        tags=("edge", "implicit-dir"),
    ),
    Case(
        id="edge-opq-implicit-dir-entry",
        title="opaque whiteout layer without explicit directory tar entries",
        label="unspecified",
        clauses=("UNSPECIFIED",),
        rationale=(
            "d/ and d/old/ headers are omitted in L1; only d/.wh..wh..opq and d/new are present. "
            "Oracle accepts implicit parents and expects d/new."
        ),
        layers=(
            L(d("d"), d("d/old"), f("d/old/x", "x")),
            L(opq("d"), f("d/new", "n")),
        ),
        tags=("edge", "implicit-dir", "opaque"),
    ),
    Case(
        id="edge-opq-missing-dir",
        title="opaque whiteout in a directory absent from lower layers and without a dir entry",
        label="unspecified",
        clauses=("UNSPECIFIED",),
        rationale=(
            "Spec does not say whether an opaque marker creates a missing directory. Oracle "
            "creates newd/ (least-surprise for a directory marker)."
        ),
        layers=(
            L(f("z", "z")),
            L(opq("newd")),
        ),
        tags=("edge", "implicit-dir", "opaque"),
    ),
    Case(
        id="edge-wh-implicit-parent-readd",
        title="whiteout directory then re-add a child without an explicit dir entry",
        label="unspecified",
        clauses=("UNSPECIFIED",),
        rationale="L1 has .wh.d and d/y but no d/ header; oracle removes lower d/ then creates d/y.",
        layers=(
            L(d("d"), f("d/x", "x")),
            L(wh("d"), f("d/y", "y")),
        ),
        tags=("edge", "implicit-dir"),
    ),
    Case(
        id="edge-opq-redundant-explicit",
        title="opaque whiteout alongside redundant explicit whiteouts for its children",
        label="unspecified",
        clauses=("UNSPECIFIED",),
        rationale="Both forms target the same lower children; oracle expects d/new alone.",
        layers=(
            L(d("d"), f("d/a", "a"), f("d/b", "b")),
            L(d("d"), opq("d"), wh("d/a"), wh("d/b"), f("d/new", "n")),
        ),
        tags=("edge", "opaque"),
    ),
    Case(
        id="edge-wh-in-dir-deleted-same-layer",
        title="whiteout inside a directory deleted by another whiteout in the same layer",
        label="unspecified",
        clauses=("UNSPECIFIED",),
        rationale=".wh.d removes lower d/; d/.wh.a targets a child of that removed directory; d/ is re-added.",
        layers=(
            L(d("d"), f("d/a", "a"), f("d/b", "b")),
            L(d("d"), wh("d"), wh("d/a")),
        ),
        tags=("edge",),
    ),
    Case(
        id="edge-symlink-parent-whiteout",
        title="whiteout path whose parent is a lower-layer symlink",
        label="unspecified",
        clauses=("UNSPECIFIED",),
        rationale=(
            "link is a symlink to real in lower layers; upper has link/.wh.x. Oracle treats paths "
            "lexically (no real/x deletion and link stays a symlink). Tools may follow the symlink, "
            "reject the entry, or replace link."
        ),
        layers=(
            L(d("real"), f("real/x", "rx"), sym("link", "real")),
            L(wh("link/x")),
        ),
        tags=("edge", "symlink", "security"),
    ),
    # ------------------------------------------------------------------ G. SHOULD: invalid .wh.
    Case(
        id="should-empty-wh-root",
        title="empty-basename .wh. marker at root should return an error",
        label="SHOULD",
        clauses=("WH_EMPTY",),
        rationale="layer.md L248: a .wh. file without a basename is invalid and implementations SHOULD error.",
        layers=(
            L(f("keep", "k")),
            L(Entry(".wh.", "file", content="")),
        ),
        expect_error=True,
        tags=("should", "invalid"),
    ),
    Case(
        id="should-empty-wh-subdir",
        title="empty-basename .wh. marker in a subdirectory should return an error",
        label="SHOULD",
        clauses=("WH_EMPTY",),
        rationale="The SHOULD-error rule applies to .wh. in any directory.",
        layers=(
            L(d("d"), f("d/keep", "k")),
            L(d("d"), Entry("d/.wh.", "file", content="")),
        ),
        expect_error=True,
        tags=("should", "invalid"),
    ),
    Case(
        id="should-empty-wh-dot-slash",
        title="./.wh. marker should return an error",
        label="SHOULD",
        clauses=("WH_EMPTY",),
        rationale="./ does not change the basename .wh.; it is still invalid.",
        layers=(
            L(f("keep", "k")),
            L(Entry("./.wh.", "file", content="")),
        ),
        expect_error=True,
        tags=("should", "invalid", "format"),
    ),
    Case(
        id="should-empty-wh-with-other-entries",
        title="invalid .wh. alongside valid entries and a whiteout should still error",
        label="SHOULD",
        clauses=("WH_EMPTY",),
        rationale="Encountering .wh. should produce an error rather than silently ignoring the marker.",
        layers=(
            L(f("a", "a"), f("b", "b")),
            L(wh("a"), Entry(".wh.", "file", content=""), f("b", "b2")),
        ),
        expect_error=True,
        tags=("should", "invalid"),
    ),
    Case(
        id="should-empty-wh-in-opq-dir",
        title="invalid .wh. inside a directory with an opaque whiteout",
        label="SHOULD",
        clauses=("WH_EMPTY",),
        rationale="The invalid marker should still be detected when combined with .wh..wh..opq.",
        layers=(
            L(d("d"), f("d/a", "a")),
            L(d("d"), opq("d"), Entry("d/.wh.", "file", content="")),
        ),
        expect_error=True,
        tags=("should", "invalid", "opaque"),
    ),
]


def validate_case(case: Case) -> None:
    """Validate structural rules for a case; raises ValueError on mistakes."""
    if case.label not in LABELS:
        raise ValueError(f"{case.id}: bad label {case.label!r}")
    for clause in case.clauses:
        if clause not in CLAUSES:
            raise ValueError(f"{case.id}: unknown clause {clause!r}")
    if not case.layers:
        raise ValueError(f"{case.id}: case must have at least one layer")
    invalid_markers = 0
    for layer in case.layers:
        seen: set[str] = set()
        for entry in layer.entries:
            path = normalize_path(entry.path)
            if path == "":
                raise ValueError(f"{case.id}: root path entry not allowed: {entry.path!r}")
            if path in DOCKER_SYNTHETIC or any(path.startswith(s + "/") for s in ("dev", "proc", "sys")):
                raise ValueError(f"{case.id}: path collides with docker synthetic entries: {path!r}")
            if path in seen:
                raise ValueError(f"{case.id}: duplicate tar path in one layer: {path!r}")
            seen.add(path)
            marker = classify_marker(path)
            if marker is not None:
                if entry.kind != "file" or entry.content != "":
                    raise ValueError(f"{case.id}: whiteout marker must be empty file: {entry.path!r}")
                if marker.kind == "invalid":
                    invalid_markers += 1
            elif entry.kind == "symlink" and not entry.linkname:
                raise ValueError(f"{case.id}: symlink missing linkname: {entry.path!r}")
    if case.expect_error:
        if case.label != "SHOULD":
            raise ValueError(f"{case.id}: expect_error cases must be labelled SHOULD")
        if invalid_markers == 0:
            raise ValueError(f"{case.id}: expect_error without invalid .wh. marker")
    elif invalid_markers:
        raise ValueError(f"{case.id}: invalid .wh. marker present but expect_error not set")
    # Directory entries: vectors that expect an exact tree must carry explicit
    # tar directory entries for every parent directory, so tar-replay tools
    # (crane, syft) and filesystem tools (umoci, docker) observe the same tree.
    # Only cases explicitly marked as implicit-dir/security edges may omit them.
    if not any(tag in case.tags for tag in ("implicit-dir", "security")):
        import posixpath

        explicit_dirs: set[str] = set()
        for layer in case.layers:
            norm = [(normalize_path(e.path), e) for e in layer.entries]
            layer_dirs = {p for p, e in norm if e.kind == "dir"}
            known_dirs = explicit_dirs | layer_dirs
            for path, _entry in norm:
                parent = posixpath.dirname(path)
                if parent and parent not in known_dirs:
                    raise ValueError(f"{case.id}: entry {path!r} lacks an explicit directory entry for {parent!r}")
            explicit_dirs |= layer_dirs

    expected = expected_for_case(case)
    if case.expect_error and expected.outcome != "error":
        raise ValueError(f"{case.id}: oracle did not produce error")
    if not case.expect_error and expected.outcome != "tree":
        raise ValueError(f"{case.id}: oracle unexpectedly errored: {expected.error}")


@lru_cache(maxsize=1)
def _validated_cases() -> tuple[Case, ...]:
    ids: set[str] = set()
    for case in CASES:
        if case.id in ids:
            raise ValueError(f"duplicate case id: {case.id}")
        ids.add(case.id)
        validate_case(case)
    return tuple(CASES)


def get_cases() -> list[Case]:
    """Return the validated corpus in stable order."""
    return list(_validated_cases())


def get_case(case_id: str) -> Case:
    for case in get_cases():
        if case.id == case_id:
            return case
    raise KeyError(f"unknown case id: {case_id}")


def case_counts() -> dict[str, int]:
    counts: dict[str, int] = {"total": 0, "MUST": 0, "SHOULD": 0, "unspecified": 0}
    for case in get_cases():
        counts["total"] += 1
        counts[case.label] += 1
    return counts
