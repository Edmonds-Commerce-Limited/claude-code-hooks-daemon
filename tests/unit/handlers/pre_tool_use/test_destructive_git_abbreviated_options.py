"""git reads any unambiguous prefix of a long option, so destructive_git must as well.

`git branch --del x` is `--delete`, `--forc` is `--force`, `--rem` is `--remotes`; the
same holds for `git push --del`, `--mir` and `--pru`. A prefix of fewer than three
characters after the dashes is not read as a flag. Real throwaway repositories.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import (
    DestructiveGitHandler,
    _resolve_long,
)

_GIT_IDENTITY = (
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.invalid",
    "-c",
    "commit.gpgsign=false",
)


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *_GIT_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return result.stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with a pushed branch ``merged-one``."""
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    work = tmp_path / "work"
    _git(tmp_path, "init", "-b", "main", str(work))
    _git(work, "remote", "add", "origin", str(remote))
    (work / "base").write_text("base")
    _git(work, "add", "base")
    _git(work, "commit", "-m", "base")
    _git(work, "push", "-u", "origin", "main")
    _git(work, "branch", "merged-one")
    _git(work, "push", "origin", "merged-one")
    _git(work, "fetch", "origin")
    return work


def _decide(command: str, cwd: Path) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    handler = DestructiveGitHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


class TestResolveLong:
    OPTIONS = frozenset({"--delete", "--force", "--format", "--remotes"})

    @pytest.mark.parametrize(
        ("typed", "expected"),
        [
            ("--delete", "--delete"),
            ("--del", "--delete"),
            ("--delet", "--delete"),
            ("--forc", "--force"),
            ("--rem", "--remotes"),
        ],
    )
    def test_an_unambiguous_prefix_is_the_option(self, typed: str, expected: str) -> None:
        assert _resolve_long(typed, self.OPTIONS) == expected

    @pytest.mark.parametrize("typed", ["--de", "--for", "--zzz", "--del=x"])
    def test_a_short_ambiguous_or_unknown_text_is_left_alone(self, typed: str) -> None:
        assert _resolve_long(typed, self.OPTIONS) == typed


@pytest.mark.parametrize(
    "command",
    [
        "git branch --del merged-one",
        "git branch --delet merged-one",
        "git branch --delete merged-one",
        "git branch --del --forc merged-one",
        "git branch --del --force merged-one",
        "git branch --delete --forc merged-one",
    ],
)
def test_an_abbreviated_typed_local_delete_is_denied(repo: Path, command: str) -> None:
    assert _decide(command, repo) == Decision.DENY


def test_a_remotes_abbreviation_is_handled_as_a_remote_tracking_delete(repo: Path) -> None:
    """`--rem -d` names no branch: it is judged exactly as `--remotes -d` is."""
    assert _decide("git branch --rem -d origin/merged-one", repo) == _decide(
        "git branch --remotes -d origin/merged-one", repo
    )


@pytest.mark.parametrize("flag", ["--del", "--dele", "--delet"])
def test_an_abbreviated_push_delete_is_judged_like_push_delete(repo: Path, flag: str) -> None:
    assert _decide(f"git push origin {flag} merged-one", repo) == _decide(
        "git push origin --delete merged-one", repo
    )


@pytest.mark.parametrize(
    "command",
    ["git push origin --mir", "git push origin --mirr", "git push origin --pru", "git push --prun"],
)
def test_an_abbreviated_ref_dropping_push_is_denied(repo: Path, command: str) -> None:
    assert _decide(command, repo) == Decision.DENY


@pytest.mark.parametrize("command", ["git push origin --for main", "git push origin --forc main"])
def test_an_abbreviated_force_push_is_denied(repo: Path, command: str) -> None:
    assert _decide(command, repo) == Decision.DENY


def test_an_ordinary_branch_list_is_untouched(repo: Path) -> None:
    assert _decide("git branch --list", repo) == Decision.ALLOW
