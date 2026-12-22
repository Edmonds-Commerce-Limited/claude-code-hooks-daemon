"""Remote-tracking refs of a remote that is not configured (GitHub #1025).

``git remote remove`` normally takes its refs with it; a ref left under
``refs/remotes/<gone>/`` has no fetch that updates it and no delete route. One whose tip
the default branch's tracking ref already holds loses nothing when it goes, so the
sweep's ``--remote`` half removes it by compare-and-swap. Anything else stays and is
reported.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.orphan_remote_refs import delete_orphans, find_orphans

_GIT = "git"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [_GIT, "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=Timeout.GIT_WORKTREE,
    ).stdout.strip()


def _commit(repo: Path, name: str) -> str:
    (repo / name).write_text(name + "\n", encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", name)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A clone of an origin whose main holds ``merged``; ``unmerged`` sits on a side line."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "init", "-q", "-b", "main", str(work))
    _git(work, "config", "user.email", "t@example.invalid")
    _git(work, "config", "user.name", "t")
    _git(work, "remote", "add", "origin", str(origin))
    _commit(work, "base")
    _commit(work, "merged")
    _git(work, "push", "-q", "origin", "main")
    _git(work, "fetch", "-q", "origin")
    _git(work, "checkout", "-q", "-b", "side")
    _commit(work, "unmerged")
    _git(work, "checkout", "-q", "main")
    return work


def _tip(repo: Path, rev: str) -> str:
    return _git(repo, "rev-parse", rev)


def _ref_exists(repo: Path, ref: str) -> bool:
    return (
        subprocess.run(
            [_GIT, "-C", str(repo), "show-ref", "--verify", "--quiet", ref],
            check=False,
            timeout=Timeout.GIT_WORKTREE,
        ).returncode
        == 0
    )


def test_a_merged_ref_of_a_gone_remote_is_proven(repo: Path) -> None:
    _git(repo, "update-ref", "refs/remotes/backup/x", _tip(repo, "main~1"))
    found = find_orphans(repo, remote="origin", default="main")
    assert [o.ref for o in found.proven] == ["refs/remotes/backup/x"]
    assert found.kept == ()


def test_an_unmerged_ref_of_a_gone_remote_is_kept_with_why(repo: Path) -> None:
    _git(repo, "update-ref", "refs/remotes/backup/y", _tip(repo, "side"))
    found = find_orphans(repo, remote="origin", default="main")
    assert found.proven == ()
    assert len(found.kept) == 1
    assert "refs/remotes/backup/y" in found.kept[0]
    assert "origin/main" in found.kept[0]


def test_a_configured_remotes_ref_is_not_an_orphan(repo: Path) -> None:
    _git(repo, "update-ref", "refs/remotes/origin/old", _tip(repo, "main~1"))
    found = find_orphans(repo, remote="origin", default="main")
    assert found.proven == ()
    assert found.kept == ()


def test_a_remote_whose_name_has_a_slash_owns_its_refs(repo: Path) -> None:
    _git(repo, "remote", "add", "team/mirror", str(repo))
    _git(repo, "update-ref", "refs/remotes/team/mirror/x", _tip(repo, "main~1"))
    assert find_orphans(repo, remote="origin", default="main").proven == ()


def test_a_ref_a_configured_fetch_writes_is_not_an_orphan(repo: Path) -> None:
    _git(repo, "config", "--add", "remote.origin.fetch", "+refs/heads/*:refs/remotes/elsewhere/*")
    _git(repo, "update-ref", "refs/remotes/elsewhere/x", _tip(repo, "main~1"))
    assert find_orphans(repo, remote="origin", default="main").proven == ()


def test_no_default_tracking_ref_proves_nothing(repo: Path) -> None:
    _git(repo, "update-ref", "refs/remotes/backup/x", _tip(repo, "main~1"))
    found = find_orphans(repo, remote="origin", default="trunk")
    assert found.proven == ()
    assert found.kept and "origin/trunk" in found.kept[0]


def test_apply_deletes_the_proven_ref(repo: Path) -> None:
    _git(repo, "update-ref", "refs/remotes/backup/x", _tip(repo, "main~1"))
    found = find_orphans(repo, remote="origin", default="main")
    deleted, failed = delete_orphans(repo, found.proven)
    assert deleted == ("refs/remotes/backup/x",)
    assert failed == ()
    assert not _ref_exists(repo, "refs/remotes/backup/x")


def test_a_ref_that_moved_after_the_proof_is_not_deleted(repo: Path) -> None:
    _git(repo, "update-ref", "refs/remotes/backup/x", _tip(repo, "main~1"))
    found = find_orphans(repo, remote="origin", default="main")
    _git(repo, "update-ref", "refs/remotes/backup/x", _tip(repo, "side"))
    deleted, failed = delete_orphans(repo, found.proven)
    assert deleted == ()
    assert len(failed) == 1 and "refs/remotes/backup/x" in failed[0]
    assert _tip(repo, "refs/remotes/backup/x") == _tip(repo, "side")


def test_a_gone_remotes_head_symref_goes_without_touching_its_target(repo: Path) -> None:
    _git(repo, "update-ref", "refs/remotes/backup/main", _tip(repo, "side"))
    _git(repo, "symbolic-ref", "refs/remotes/backup/HEAD", "refs/remotes/backup/main")
    found = find_orphans(repo, remote="origin", default="main")
    assert [o.ref for o in found.proven] == ["refs/remotes/backup/HEAD"]
    deleted, _failed = delete_orphans(repo, found.proven)
    assert deleted == ("refs/remotes/backup/HEAD",)
    assert _tip(repo, "refs/remotes/backup/main") == _tip(repo, "side")


def test_a_symref_made_plain_after_the_proof_is_not_deleted(repo: Path) -> None:
    """Review F1: the symbolic route has no old value, so it must refuse a plain ref."""
    _git(repo, "update-ref", "refs/remotes/backup/main", _tip(repo, "side"))
    _git(repo, "symbolic-ref", "refs/remotes/backup/HEAD", "refs/remotes/backup/main")
    found = find_orphans(repo, remote="origin", default="main")
    _git(repo, "update-ref", "--no-deref", "refs/remotes/backup/HEAD", _tip(repo, "side"))
    deleted, failed = delete_orphans(repo, found.proven)
    assert deleted == ()
    assert len(failed) == 1 and "refs/remotes/backup/HEAD" in failed[0]
    assert _tip(repo, "refs/remotes/backup/HEAD") == _tip(repo, "side")


def test_a_plain_ref_made_symbolic_after_the_proof_never_deletes_its_target(repo: Path) -> None:
    """The plain route must delete the ref itself, never the ref a later symref names."""
    proven_tip = _tip(repo, "main~1")
    _git(repo, "update-ref", "refs/remotes/backup/x", proven_tip)
    found = find_orphans(repo, remote="origin", default="main")
    _git(repo, "update-ref", "refs/heads/keep", proven_tip)
    _git(repo, "update-ref", "-d", "refs/remotes/backup/x")
    _git(repo, "symbolic-ref", "refs/remotes/backup/x", "refs/heads/keep")
    delete_orphans(repo, found.proven)
    assert _tip(repo, "refs/heads/keep") == proven_tip


class TestARefDirectlyUnderRemotes:
    """This repository holds refs/remotes/pr349, with no remote segment at all."""

    def test_it_is_found_and_no_remote_named_as_its_prefix_owns_it(self, repo: Path) -> None:
        _git(repo, "remote", "add", "pr", str(repo))
        _git(repo, "update-ref", "refs/remotes/pr349", _tip(repo, "main~1"))
        found = find_orphans(repo, remote="origin", default="main")
        assert [o.ref for o in found.proven] == ["refs/remotes/pr349"]

    def test_it_is_kept_when_not_held(self, repo: Path) -> None:
        _git(repo, "update-ref", "refs/remotes/pr349", _tip(repo, "side"))
        found = find_orphans(repo, remote="origin", default="main")
        assert found.proven == ()
        assert found.kept and "refs/remotes/pr349" in found.kept[0]


def test_the_local_default_must_hold_it_too(repo: Path) -> None:
    """Review F3: a stale tracking ref is the only holder unless the local default agrees."""
    _git(repo, "update-ref", "refs/remotes/backup/x", _tip(repo, "main"))
    _git(repo, "checkout", "-q", "side")
    _git(repo, "update-ref", "refs/heads/main", _tip(repo, "main~1"))
    found = find_orphans(repo, remote="origin", default="main")
    assert found.proven == ()
    assert found.kept and "not held by main" in found.kept[0]
