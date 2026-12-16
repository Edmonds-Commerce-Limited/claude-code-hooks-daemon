"""One ``branch-sweep --clean --remote --apply`` judges a local branch after its remote copy went.

A merged agent branch with a remote copy is refused as a local-only delete while the
remote copy exists (it would leave an unrecorded orphan). The dry run says it would
delete both, so one apply must delete both: the remote delete runs first and the local
verdict reads the state after it. A remote delete that failed leaves the local branch.
Real repositories with a bare remote.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_cleanup
from claude_code_hooks_daemon.core.branch_cleanup import CleanupReport, clean_sweep

_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "PATH": "/usr/bin:/bin",
}
_CONFIG = BranchesConfig(default="main", integration_lines=["release/*"])
_AGENT = "agent-abc123"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(repo)},
    ).stdout


@pytest.fixture
def bare(tmp_path: Path) -> Path:
    path = tmp_path / "remote.git"
    _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(path))
    return path


@pytest.fixture
def repo(tmp_path: Path, bare: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-b", "main")
    (path / ".gitignore").write_text("untracked/\n", encoding="utf-8")
    _git(path, "add", ".gitignore")
    _git(path, "commit", "-m", "Initial commit")
    _git(path, "remote", "add", "origin", str(bare))
    _git(path, "push", "--quiet", "origin", "main")
    return path


@pytest.fixture
def merged_agent_branch(repo: Path) -> str:
    """An agent branch pushed, local copy kept, merged into a pushed declared line."""
    _git(repo, "checkout", "-q", "-b", "release/1")
    _git(repo, "push", "--quiet", "origin", "release/1")
    _git(repo, "checkout", "-q", "-b", _AGENT)
    (repo / "agent.txt").write_text("agent\n", encoding="utf-8")
    _git(repo, "add", "agent.txt")
    _git(repo, "commit", "-m", "Agent work")
    _git(repo, "push", "--quiet", "origin", _AGENT)
    _git(repo, "checkout", "-q", "release/1")
    _git(repo, "merge", "--no-ff", "-q", "-m", f"Merge {_AGENT}", _AGENT)
    _git(repo, "push", "--quiet", "origin", "release/1")
    _git(repo, "checkout", "-q", "main")
    return _AGENT


def _local(repo: Path) -> set[str]:
    out = _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return set(out.split())


def _remote(bare: Path) -> set[str]:
    out = _git(bare, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return set(out.split())


def _sweep(repo: Path, *, dry_run: bool) -> CleanupReport:
    return clean_sweep(repo, _CONFIG, dry_run=dry_run, remote=True)


class TestApplyJudgesLocalAfterRemote:
    def test_dry_run_and_one_apply_agree_on_both_copies(
        self, repo: Path, bare: Path, merged_agent_branch: str
    ) -> None:
        dry = _sweep(repo, dry_run=True)
        assert any(c.startswith(f"would delete {_AGENT} ") for c in dry.commands)
        assert any(c.startswith(f"would delete remote origin/{_AGENT} ") for c in dry.commands)

        report = _sweep(repo, dry_run=False)

        assert _AGENT not in _remote(bare)
        assert _AGENT not in _local(repo)
        assert report.deleted == (_AGENT,)
        assert report.deleted_remote == (f"origin/{_AGENT}",)
        assert not any("no record" in line for line in report.skipped)

    def test_a_failed_remote_delete_keeps_the_local_branch(
        self, repo: Path, bare: Path, merged_agent_branch: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refused(
            repo_: Path, remote: str, tips: dict[str, str]
        ) -> tuple[list[str], list[str]]:
            return [], [f"{remote}/{name}: refused" for name in tips]

        monkeypatch.setattr(branch_cleanup, "push_leased_deletes", refused)

        report = _sweep(repo, dry_run=False)

        assert _AGENT in _remote(bare)
        assert _AGENT in _local(repo)
        assert report.deleted == ()
        assert report.deleted_remote == ()
