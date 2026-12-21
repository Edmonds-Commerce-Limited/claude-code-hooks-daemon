"""``branch-sweep --clean --remote`` disposes of orphan remote-tracking refs (GitHub #1025).

A ref under ``refs/remotes/<gone>/`` that ``origin/main`` holds is removed by the
remote half and reported; an unheld one stays with its reason; the local-only sweep
leaves them all alone. The proof itself is tested in ``test_orphan_remote_refs.py``.
"""

from __future__ import annotations

from pathlib import Path

from claude_code_hooks_daemon.core.branch_cleanup import render
from tests.unit.core.test_branch_cleanup_remote import _commit, _git, _sweep, bare, repo

_ = (bare, repo)

_MERGED_REF = "refs/remotes/backup/old-topic"
_UNMERGED_REF = "refs/remotes/backup/open-topic"


def _orphans(repo: Path) -> None:
    """One orphan origin/main holds, one it does not, from a remote that was removed."""
    merged = _git(repo, "rev-parse", "main").strip()
    _git(repo, "checkout", "-q", "-b", "side")
    _commit(repo, "side")
    unmerged = _git(repo, "rev-parse", "HEAD").strip()
    _git(repo, "checkout", "-q", "main")
    _git(repo, "fetch", "-q", "origin")
    _git(repo, "update-ref", _MERGED_REF, merged)
    _git(repo, "update-ref", _UNMERGED_REF, unmerged)


def _refs(repo: Path) -> set[str]:
    out = _git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes/backup")
    return {line for line in out.splitlines() if line}


def test_the_preview_names_the_held_orphan_and_why_the_other_stays(
    repo: Path, tmp_path: Path
) -> None:
    _orphans(repo)
    report = _sweep(repo, tmp_path, dry_run=True)
    assert any(_MERGED_REF in line and "origin/main" in line for line in report.commands)
    assert any(_UNMERGED_REF in line for line in report.skipped)
    assert report.next_command is not None
    assert _refs(repo) == {_MERGED_REF, _UNMERGED_REF}


def test_apply_removes_only_the_held_orphan(repo: Path, tmp_path: Path) -> None:
    _orphans(repo)
    report = _sweep(repo, tmp_path)
    assert report.deleted_orphan_refs == (_MERGED_REF,)
    assert _refs(repo) == {_UNMERGED_REF}


def test_a_removed_orphan_is_never_reported_as_a_remote_delete(repo: Path, tmp_path: Path) -> None:
    """Review F2: nothing was pushed, so it must not read as a branch deleted on a remote."""
    _orphans(repo)
    report = _sweep(repo, tmp_path)
    assert not any("old-topic" in name for name in report.deleted_remote)
    lines = render(report)
    assert any(_MERGED_REF in line and "nothing pushed" in line for line in lines)
    assert not any(line.startswith("Deleted remote") and "old-topic" in line for line in lines)


def test_the_local_sweep_leaves_orphans_alone(repo: Path, tmp_path: Path) -> None:
    _orphans(repo)
    _sweep(repo, tmp_path, remote=False)
    assert _refs(repo) == {_MERGED_REF, _UNMERGED_REF}
