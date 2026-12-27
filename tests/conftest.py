from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def tool_dir() -> Path:
    """Directory with pinned umoci/crane/syft binaries for live tests.

    Live tests are expected to fail (not skip) when the live environment is
    missing: CI installs the tools with experiments/fetch_tools.sh.
    """
    candidates: list[Path] = []
    if os.environ.get("WHITEOUT_TOOLS_DIR"):
        candidates.append(Path(os.environ["WHITEOUT_TOOLS_DIR"]))
    candidates.append(ROOT / ".runtime" / "tools")
    for candidate in candidates:
        if all((candidate / name).is_file() for name in ("umoci", "crane", "syft")):
            if shutil.which("docker") is None:
                pytest.fail("live tests need docker on PATH")
            return candidate
    pytest.fail("live tool binaries not found; run experiments/fetch_tools.sh or set WHITEOUT_TOOLS_DIR")
