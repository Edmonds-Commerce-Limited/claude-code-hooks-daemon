"""Long-option resolution the way git does it: an exact name, else a unique prefix of any length."""

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.git_long_options import (
    AmbiguousOptionError,
    resolve_long_option,
)


@pytest.mark.parametrize(
    ("command", "argument", "expected"),
    [
        ("fetch", "--force", "--force"),
        ("fetch", "--forc", "--force"),
        ("fetch", "--fo", "--force"),
        ("fetch", "--fil", "--filter"),
        ("fetch", "--force=yes", "--force"),
        ("fetch", "--no-fo", "--no-force"),
        ("fetch", "--fet", None),
        ("fetch", "--", None),
        ("fetch", "--zzz", None),
        ("pull", "--fo", "--force"),
        ("pull", "--ff", "--ff"),
        ("push", "--force", "--force"),
        ("push", "--force-w", "--force-with-lease"),
        ("branch", "--del", "--delete"),
        ("branch", "--d", "--delete"),
        ("switch", "--force-c", "--force-create"),
        ("switch", "--cr", "--create"),
        ("worktree add", "--det", "--detach"),
        ("update-ref", "--no-d", "--no-deref"),
        ("rebase", "--ro", "--root"),
    ],
)
def test_a_name_or_unique_prefix_resolves_to_the_full_option(
    command: str, argument: str, expected: str | None
) -> None:
    assert resolve_long_option(command, argument) == expected


@pytest.mark.parametrize(
    ("command", "argument"),
    [
        ("fetch", "--f"),
        ("pull", "--f"),
        ("push", "--forc"),
        ("switch", "--forc"),
        ("rebase", "--r"),
        ("fetch", "--n"),
    ],
)
def test_an_ambiguous_prefix_is_refused_as_git_refuses_it(command: str, argument: str) -> None:
    with pytest.raises(AmbiguousOptionError):
        resolve_long_option(command, argument)


def test_an_unknown_subcommand_fails_fast() -> None:
    with pytest.raises(KeyError):
        resolve_long_option("no-such-command", "--force")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)


def test_git_itself_agrees_for_fetch(tmp_path: Path) -> None:
    """`--fo` is accepted and `--f` is rejected as ambiguous by the installed git."""
    done = subprocess.run(
        ["git", "init", "-q", str(tmp_path / "w")], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0
    work = tmp_path / "w"
    accepted = _git(work, "fetch", "--fo", ".")
    assert "ambiguous" not in accepted.stderr
    assert "unknown option" not in accepted.stderr
    ambiguous = _git(work, "fetch", "--f", ".")
    assert ambiguous.returncode != 0
    assert "ambiguous" in ambiguous.stderr
