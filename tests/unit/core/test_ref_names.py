"""The shared ref-name resolver and short-flag reader, against real git for the DWIM cases."""

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.ref_names import (
    branch_of_ref,
    destination_branch,
    short_flag_letters,
)

_IDENTITY = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("x", "x"),
        ("heads/x", "x"),
        ("refs/heads/x", "x"),
        ("refs/heads/a/b", "a/b"),
        ("heads/a/b", "a/b"),
        ("tags/x", None),
        ("refs/tags/x", None),
        ("remotes/origin/x", None),
        ("refs/remotes/origin/x", None),
        ("refs/hooks-daemon/active-wip", None),
        ("refs/notes/x", None),
        ("", None),
    ],
)
def test_branch_of_ref_maps_a_name_the_way_git_does(ref: str, expected: str | None) -> None:
    assert branch_of_ref(ref) == expected


@pytest.mark.parametrize("ref", ["x", "main", "HEAD"])
def test_a_full_ref_only_reading_names_no_branch_for_a_bare_word(ref: str) -> None:
    assert branch_of_ref(ref, bare=False) is None


@pytest.mark.parametrize(
    ("ref", "expected"),
    [("refs/heads/x", "x"), ("heads/x", "x"), ("refs/tags/x", None)],
)
def test_a_full_ref_only_reading_still_maps_the_qualified_spellings(
    ref: str, expected: str | None
) -> None:
    assert branch_of_ref(ref, bare=False) == expected


@pytest.mark.parametrize(
    ("argument", "letters"),
    [
        ("-fB", {"f", "B"}),
        ("-Bf", {"B", "f"}),
        ("-B", {"B"}),
        ("-dr", {"d", "r"}),
        ("--force", set()),
        ("--", set()),
        ("-", set()),
        ("main", set()),
    ],
)
def test_short_flag_letters_reads_a_cluster_as_a_set(argument: str, letters: set[str]) -> None:
    assert short_flag_letters(argument) == frozenset(letters)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with branches `feature` and `both`, tag `both`, and tag `only-tag`."""
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "-b", "main", str(work))
    _git(work, "commit", "-q", "--allow-empty", "-m", "base")
    _git(work, "branch", "feature")
    _git(work, "branch", "both")
    _git(work, "update-ref", "refs/tags/both", "HEAD")
    _git(work, "update-ref", "refs/tags/only-tag", "HEAD")
    return work


@pytest.mark.parametrize(
    ("destination", "expected"),
    [
        ("feature", "feature"),
        ("heads/feature", "feature"),
        ("refs/heads/feature", "feature"),
        ("both", "both"),
        ("only-tag", None),
        ("tags/only-tag", None),
        ("refs/tags/only-tag", None),
        ("remotes/origin/feature", None),
        ("brand-new", "brand-new"),
    ],
)
def test_destination_branch_follows_git_for_a_bare_name(
    repo: Path, destination: str, expected: str | None
) -> None:
    assert destination_branch(repo, destination) == expected


def test_git_agrees_a_heads_destination_writes_the_branch(repo: Path) -> None:
    """The mapping is checked against git itself: `heads/x` moves refs/heads/x."""
    _git(repo, "commit", "-q", "--allow-empty", "-m", "more")
    before = _git(repo, "rev-parse", "refs/heads/feature")
    _git(repo, "fetch", "-q", "-f", ".", "main:heads/feature")
    assert _git(repo, "rev-parse", "refs/heads/feature") != before
    assert destination_branch(repo, "heads/feature") == "feature"
