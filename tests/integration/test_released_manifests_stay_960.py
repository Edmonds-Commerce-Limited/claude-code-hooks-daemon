"""The config-changes manifest of a released version stays where that release put it (GitHub #960).

A branch cut before a release and merged after it deleted the released manifest and staged it
again. The upgrade of a project reads that file, so the loss is named here.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants import Timeout

_ROOT = Path(__file__).resolve().parents[2]
_RELEASED = "CLAUDE/UPGRADES/config-changes"
_STAGED = "CLAUDE/UPGRADES/UNRELEASED/config-changes"


def _git(root: Path, *args: str) -> list[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=Timeout.REQUEST_LONG,
    ).stdout.splitlines()


def _versions(root: Path) -> list[str]:
    """The release tags ``HEAD`` holds, the newest first."""
    return _git(
        root, "for-each-ref", "--merged=HEAD", "--sort=-v:refname", "--format=%(refname:short)",
        "refs/tags/v*",
    )  # fmt: skip


def _faults(root: Path) -> list[str]:
    """What the tree lost of the newest release, and what it stages for a released version."""
    versions = _versions(root)
    if not versions:
        return []
    shipped = _git(root, "ls-tree", "--name-only", versions[0], f"{_RELEASED}/")
    lost = [f"{name} of {versions[0]} is gone" for name in shipped if not (root / name).is_file()]
    staged = [
        f"{_STAGED}/{version}.yaml is staged, and {version} is released"
        for version in versions
        if (root / _STAGED / f"{version}.yaml").is_file()
    ]
    return lost + staged


def test_this_tree_keeps_every_released_manifest() -> None:
    if not _versions(_ROOT):
        pytest.skip("this checkout has no release tags")
    assert _faults(_ROOT) == []


@pytest.fixture
def released(tmp_path: Path) -> Path:
    """A repository whose release ``v1.0.0`` shipped a manifest."""
    manifest = tmp_path / _RELEASED / "v1.0.0.yaml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("a: 1\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@test.invalid", "commit", "-qm", "x")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@test.invalid", "tag", "v1.0.0")
    return tmp_path


def test_a_merge_that_took_the_older_side_is_named(released: Path) -> None:
    assert _faults(released) == []
    staged = released / _STAGED / "v1.0.0.yaml"
    staged.parent.mkdir(parents=True)
    (released / _RELEASED / "v1.0.0.yaml").rename(staged)
    assert _faults(released) == [
        f"{_RELEASED}/v1.0.0.yaml of v1.0.0 is gone",
        f"{_STAGED}/v1.0.0.yaml is staged, and v1.0.0 is released",
    ]


def test_the_next_version_may_be_staged(released: Path) -> None:
    staged = released / _STAGED / "v1.0.1.yaml"
    staged.parent.mkdir(parents=True)
    staged.write_text("b: 1\n", encoding="utf-8")
    assert _faults(released) == []
