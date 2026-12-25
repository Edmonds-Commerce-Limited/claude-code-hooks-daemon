"""A remote branch proven by its content is reported as that, with its restore line (#1156).

The default holds every line of such a branch but not its tip. The report called it merged and
held by the default, and left the restore command out, though no ref keeps that commit.
"""

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import (
    _proof_words,
    delete_remote_branches,
    judge_remote_branches,
    would_delete_lines,
)
from tests.support.git_fixtures import run_git
from tests.unit.core.test_delete_remote_branches import _out, _remote_heads, clone

__all__ = ["clone"]

_CONFIG = BranchesConfig()


def _rebuilt(work: Path) -> None:
    """Push ``rebuilt``: a clean merge of two commits the default holds, itself on no other ref."""
    run_git(work, "checkout", "-q", "-b", "rebuilt", "origin/main~1")
    run_git(work, "merge", "-q", "--no-ff", "-m", "merge again", "origin/done")
    run_git(work, "push", "-q", "-u", "origin", "rebuilt")
    run_git(work, "checkout", "-q", "main")
    run_git(work, "fetch", "-q", "origin")


@pytest.fixture(params=["dup", "rebuilt"])
def superseded(clone: Path, request: pytest.FixtureRequest) -> tuple[Path, str, str]:
    """``(work, name, tip)`` of a branch held by its content only."""
    name = str(request.param)
    if name == "rebuilt":
        _rebuilt(clone)
    return clone, name, _out(clone, "rev-parse", f"origin/{name}").strip()


def test_the_dry_run_says_what_was_proven(superseded: tuple[Path, str, str]) -> None:
    work, name, tip = superseded
    proof, refused = judge_remote_branches(work, _CONFIG, "main", [name])
    assert refused == []
    (line,) = would_delete_lines(_CONFIG, proof)
    assert line.startswith(f"Would delete origin/{name} at {tip[:12]} (proof: every commit of ")
    assert "proof: merged" not in line
    assert ", held by" not in line


def test_the_delete_prints_the_restore_line(superseded: tuple[Path, str, str]) -> None:
    work, name, tip = superseded
    report = delete_remote_branches(work, _CONFIG, "main", [name])
    assert report.deleted_remote == (f"origin/{name}",)
    assert report.commands == (f"git push origin {tip}:refs/heads/{name}",)
    assert f"refs/heads/{name}" not in _remote_heads(work)


def test_the_words_of_the_sweep_leave_a_sentence_as_it_is() -> None:
    """The sweep offers merged branches only; a proof that changed since is worded here."""
    assert _proof_words("every commit of x is held", "main") == "proven: every commit of x is held"
    assert _proof_words("merged", "main") == "proven merged into main"


def test_a_merged_one_reads_as_before(clone: Path) -> None:
    proof, _ = judge_remote_branches(clone, _CONFIG, "main", ["done"])
    (line,) = would_delete_lines(_CONFIG, proof)
    assert line.endswith("(proof: merged, held by origin/main)")
