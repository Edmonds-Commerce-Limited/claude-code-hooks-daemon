"""The shared ref-name resolver and short-flag reader, against real git for the DWIM cases."""

import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import ref_names
from claude_code_hooks_daemon.core.ref_names import (
    UnreadableRefError,
    branch_of_ref,
    destination_branch,
    literal_branch_of_ref,
    read_short_cluster,
    short_flag_letters,
)
from tests.support.git_fixtures import git_setup_timeout

#: The fake run_git's default: a fixture's own git budget, never the hook-path one.
_FAKE_GIT_TIMEOUT = git_setup_timeout()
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


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("refs/heads/x", "x"),
        ("refs/heads/a/b", "a/b"),
        ("x", None),
        ("main", None),
        ("HEAD", None),
        ("heads/x", None),
        ("refs/tags/x", None),
        ("refs/heads/", None),
        ("", None),
    ],
)
def test_a_literal_ref_reading_names_a_branch_only_for_a_full_heads_ref(
    ref: str, expected: str | None
) -> None:
    """`update-ref` and `symbolic-ref` do not expand a short name the way `branch` does."""
    assert literal_branch_of_ref(ref) == expected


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


@pytest.mark.parametrize(
    ("argument", "value_letters", "flags", "letter", "attached"),
    [
        ("-fB", "bB", {"f", "B"}, "B", ""),
        ("-fBx", "bB", {"f", "B"}, "B", "x"),
        ("-bnewB", "bB", {"b"}, "b", "newB"),
        ("-fbnewB", "bB", {"f", "b"}, "b", "newB"),
        ("-dm", "m", {"d", "m"}, "m", ""),
        ("-mdx", "m", {"m"}, "m", "dx"),
        ("-fd", "m", {"f", "d"}, "", ""),
        ("--force", "bB", set(), "", ""),
        ("main", "bB", set(), "", ""),
        ("-", "bB", set(), "", ""),
    ],
)
def test_a_cluster_value_letter_takes_the_rest_of_the_word(
    argument: str,
    value_letters: str,
    flags: set[str],
    letter: str,
    attached: str,
) -> None:
    cluster = read_short_cluster(argument, value_letters)
    assert cluster.flags == frozenset(flags)
    assert cluster.value_letter == letter
    assert cluster.attached == attached
    assert cluster.wants_next_word is (bool(letter) and not attached)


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


@pytest.mark.parametrize("returncode", [124, 128])
@pytest.mark.parametrize("destination", ["both", "only-tag", "feature"])
def test_a_branch_check_that_fails_is_never_read_as_no_branch(
    repo: Path, monkeypatch: pytest.MonkeyPatch, destination: str, returncode: int
) -> None:
    """Only git's exit 1 means the branch is absent; a timeout or error cannot be read."""
    real_run_git = ref_names.run_git

    def _branch_check_fails(
        cwd: Path,
        *args: str,
        timeout: float = _FAKE_GIT_TIMEOUT,
        env: Mapping[str, str] | None = None,
        stdin_text: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if args[-1].startswith("refs/heads/"):
            return subprocess.CompletedProcess(["git", *args], returncode, "", "")
        return real_run_git(cwd, *args, timeout=timeout, env=env, stdin_text=stdin_text)

    monkeypatch.setattr(ref_names, "run_git", _branch_check_fails)
    with pytest.raises(UnreadableRefError):
        destination_branch(repo, destination)


def test_git_agrees_a_heads_destination_writes_the_branch(repo: Path) -> None:
    """The mapping is checked against git itself: `heads/x` moves refs/heads/x."""
    _git(repo, "commit", "-q", "--allow-empty", "-m", "more")
    before = _git(repo, "rev-parse", "refs/heads/feature")
    _git(repo, "fetch", "-q", "-f", ".", "main:heads/feature")
    assert _git(repo, "rev-parse", "refs/heads/feature") != before
    assert destination_branch(repo, "heads/feature") == "feature"
