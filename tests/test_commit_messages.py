"""An unreleased commit message names no untracked note and no package built on this one.

`tools/check_markdown.py` sweeps the tree for both, and no sweep of the tree reads a message, which
is read in a clone, a blame and a release by people who hold neither. The patterns are the lint's,
so a page and a message are held to one list. The range is every commit past the last release tag:
one at or below it is published, and rewriting it is no repair.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
import check_markdown

ROOT = Path(__file__).parent.parent


def _git(*args: str) -> str:
    done = subprocess.run(  # noqa: S603
        ["git", "-C", str(ROOT), *args],  # noqa: S607
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return done.stdout.strip()


def _refused(message: str) -> list[str]:
    """Return each name ``message`` may not carry."""
    return check_markdown.INTERNAL.findall(message) + check_markdown.BUILT_ON.findall(message)


def test_no_unreleased_message_names_a_note_or_a_package_built_on_this_one() -> None:
    if shutil.which("git") is None or not (
        tag := _git("describe", "--tags", "--abbrev=0", "--match", "v*")
    ):
        pytest.skip("no release tag in this checkout, so there is no range to read")
    named = {
        f"{commit[:7]} {_git('show', '-s', '--format=%s', commit)}": names
        for commit in _git("rev-list", f"{tag}..HEAD").split()
        if (names := _refused(_git("show", "-s", "--format=%B", commit)))
    }
    assert not named, "state the schema and the section or the result that settles it"


def test_the_names_refused_are_the_ones_a_message_would_write() -> None:
    planning = "-".join(("valgebra", "planning"))  # noqa: FLY002
    note = "-".join(("REPORT", "12"))  # noqa: FLY002
    assert _refused(f"schema: read a pattern\n\n{planning} asks for it.") == [planning]
    assert _refused(f"schema: read a pattern\n\n{note} says why.") == [note]
    assert not _refused("schema: read a `format` by RFC 3339, as the jsonschema package does")
