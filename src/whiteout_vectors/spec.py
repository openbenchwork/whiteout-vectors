"""Pinned references to the OCI image-spec layer rules used by the oracle.

The project pins ``layer.md`` from opencontainers/image-spec main at commit
4feed4a6674e59d301b9294f187ac46acb2de99f (2026-10-22), fetched 2026-12-27.
That revision added the ``.wh.`` empty-basename SHOULD-error sentence, which
is absent from tag v1.1.1.  Line numbers below refer to that pinned snapshot.
"""

from __future__ import annotations

SPEC_COMMIT = "4feed4a6674e59d301b9294f187ac46acb2de99f"
SPEC_COMMIT_DATE = "2026-10-22"
SPEC_SNAPSHOT_DATE = "2026-12-27"
SPEC_RAW_URL = f"https://raw.githubusercontent.com/opencontainers/image-spec/{SPEC_COMMIT}/layer.md"
SPEC_BLOB_URL = f"https://github.com/opencontainers/image-spec/blob/{SPEC_COMMIT}/layer.md"
SPEC_LAYER_SHA256 = "e4bcea539746c5a63d707d9b7d1dab55990a7d2dc33a2d181d87b7636aa8092f"

LABELS = ("MUST", "SHOULD", "unspecified")

# Clause IDs used by cases.  Each quote is verbatim from the pinned layer.md
# (ellipses join non-adjacent lines and are marked with "...").
CLAUSES: dict[str, dict[str, str]] = {
    "WH_BASENAME": {
        "ref": "layer.md L226 (Representing Changes)",
        "quote": (
            "To signify that the resource `./etc/my-app-config` MUST be removed when the "
            "changeset is applied, the basename of the entry is prefixed with `.wh.`."
        ),
    },
    "WH_FILENAME": {
        "ref": "layer.md L246-247 (Whiteouts)",
        "quote": (
            "A whiteout file is an empty file with a special filename that signifies a path "
            "should be deleted. ... A whiteout filename consists of the prefix `.wh.` plus "
            "the basename of the path to be deleted."
        ),
    },
    "WH_EMPTY": {
        "ref": "layer.md L248 (Whiteouts)",
        "quote": (
            "A `.wh.` file, without a basename to delete, is invalid and implementations "
            "SHOULD return an error when encountering such an entry."
        ),
    },
    "WH_NOT_CREATE": {
        "ref": "layer.md L249 (Whiteouts)",
        "quote": (
            "As files prefixed with `.wh.` are special whiteout markers, it is not possible "
            "to create a filesystem which has a file or directory with a name beginning "
            "with `.wh.`."
        ),
    },
    "WH_HIDDEN": {
        "ref": "layer.md L250 (Whiteouts)",
        "quote": "Once a whiteout is applied, the whiteout itself MUST also be hidden.",
    },
    "WH_LOWER_ONLY": {
        "ref": "layer.md L251 (Whiteouts)",
        "quote": "Whiteout files MUST only apply to resources in lower/parent layers.",
    },
    "WH_SAME_LAYER": {
        "ref": "layer.md L252 (Whiteouts)",
        "quote": (
            "Files that are present in the same layer as a whiteout file can only be hidden "
            "by whiteout files in subsequent layers."
        ),
    },
    "WH_ORDER_SHOULD": {
        "ref": "layer.md L274 (Whiteouts)",
        "quote": (
            "Implementations SHOULD generate layers such that the whiteout files appear "
            "before sibling directory entries."
        ),
    },
    "OPQ_DEF": {
        "ref": "layer.md L278-279 (Opaque Whiteout)",
        "quote": (
            "In addition to expressing that a single entry should be removed from a lower "
            "layer, layers may remove all of the children using an opaque whiteout entry. "
            "... An opaque whiteout entry is a file with the name `.wh..wh..opq` indicating "
            "that all siblings are hidden in the lower layer."
        ),
    },
    "OPQ_ALL": {
        "ref": "layer.md L301-315 (Opaque Whiteout)",
        "quote": (
            "An opaque whiteout file hides all children of the `bin/` including "
            "sub-directories and all descendants. ... Note that this opaque file will apply "
            "to all children, including sub-directories, other resources and all "
            "descendants. ... Implementations SHOULD generate layers using explicit "
            "whiteout files, but MUST accept both."
        ),
    },
    "OPQ_EQUIV": {
        "ref": "layer.md L302-313 (Opaque Whiteout)",
        "quote": (
            "Using explicit whiteout files, this would be equivalent to the following: "
            "`bin/.wh.my-app-binary`, `bin/.wh.my-app-tools`, `bin/.wh.tools`."
        ),
    },
    "OPQ_ORDER": {
        "ref": "layer.md L336-345 (Opaque Whiteout)",
        "quote": (
            "When processing the second layer, `a/.wh..wh..opq` is applied first, before "
            "creating the new version of `a/b`, regardless of the ordering in which the "
            "whiteout file was encountered. For example, the following layer is equivalent "
            "to the layer above: [a/, a/b/, a/b/c/, a/b/c/foo, a/.wh..wh..opq]."
        ),
    },
    "APPLY_EXISTING": {
        "ref": "layer.md L238-242 (Changeset over existing files)",
        "quote": (
            "If the entry and the existing path are both directories, then the existing "
            "path's attributes MUST be replaced by those of the entry in the changeset. In "
            "all other cases, the implementation MUST do the semantic equivalent of the "
            "following: removing the file path ... recreating the file path, based on the "
            "contents and attributes of the changeset entry."
        ),
    },
    "ENTRY_TYPES": {
        "ref": "layer.md L41-47 (File Types)",
        "quote": (
            'Throughout this document section, the use of word "files" or "entries" '
            "includes the following, where supported: regular files, directories, sockets, "
            "symbolic links, block devices, character devices, FIFOs."
        ),
    },
    "NO_WH_REGULAR": {
        "ref": "layer.md L230-232 (Applying Changesets)",
        "quote": (
            "Layer Changesets ... are _applied_, rather than simply extracted as tar "
            "archives. ... In the absence of any whiteout files in a layer changeset, the "
            "archive is extracted like a regular tar archive."
        ),
    },
    "LAYER_MEDIA": {
        "ref": "layer.md L21-29 (Distributable Format / media types)",
        "quote": (
            "Layer Changesets for the media type `application/vnd.oci.image.layer.v1.tar` "
            "MUST be packaged in tar archive. ... `+gzip` ... `+zstd` media types."
        ),
    },
    "UNSPECIFIED": {
        "ref": "layer.md (no clause)",
        "quote": (
            "The pinned layer.md states no rule for this interaction; the oracle applies "
            "the least-surprise tree. Divergences are recorded as observations, not "
            "specification violations."
        ),
    },
}

LABEL_DEFINITIONS: dict[str, str] = {
    "MUST": (
        "Expected tree follows from an explicit MUST/MUST NOT clause or a definitional "
        "statement / worked example in the pinned layer.md. A divergence is a hard finding."
    ),
    "SHOULD": (
        "Expected outcome is a SHOULD recommendation in layer.md. Divergence is a soft "
        "finding (non-compliance is permitted but should be reported)."
    ),
    "unspecified": (
        "layer.md is silent or ambiguous for this interaction. The oracle picks one "
        "reasonable tree; divergence is an observation about interoperability, not a bug."
    ),
}
