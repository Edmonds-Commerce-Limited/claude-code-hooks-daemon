"""``branch-sweep --clean --remote`` (Plan 00571 Task 2.2, issue #165).

Deletes provably merged REMOTE branches as well as local ones, by the remote
guard's own proof, reporting one line per deleted branch (no restore command). Real repositories with a
bare remote: the subject is what the remote actually holds afterwards.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_cleanup, branch_delete_exec
from claude_code_hooks_daemon.core.branch_cleanup import CleanupReport, clean_sweep, render
from tests.support import forwarded_socket

_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "PATH": "/usr/bin:/bin",
}
_CONFIG = BranchesConfig(default="main", exempt=["users/*"])


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(repo)},
    ).stdout


def _commit(repo: Path, name: str) -> None:
    filename = f"{name.replace('/', '-')}.txt"
    (repo / filename).write_text(f"{name}\n", encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-m", f"Add {filename}")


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


def _pushed(repo: Path, name: str, *, merge: bool, keep_local: bool = True) -> str:
    _git(repo, "checkout", "-q", "-b", name)
    _commit(repo, name)
    _git(repo, "push", "--quiet", "origin", name)
    _git(repo, "checkout", "-q", "main")
    if merge:
        _git(repo, "merge", "--no-ff", "-q", "-m", f"Merge {name}", name)
        _git(repo, "push", "--quiet", "origin", "main")
    tip = _git(repo, "rev-parse", f"refs/heads/{name}").strip()
    if not keep_local:
        _git(repo, "branch", "-q", "-D", name)
    return tip


def _remote_branches(bare: Path) -> set[str]:
    out = _git(bare, "for-each-ref", "--format=%(refname)", "refs/heads")
    return {line.removeprefix("refs/heads/") for line in out.splitlines() if line}


def _sweep(repo: Path, tmp_path: Path, **kwargs: bool) -> CleanupReport:
    return clean_sweep(
        repo,
        _CONFIG,
        dry_run=kwargs.get("dry_run", False),
        remote=kwargs.get("remote", True),
    )


class TestRemoteClean:
    def test_the_remote_delete_push_carries_the_forwarded_socket(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pushed(repo, "feat", merge=True)
        seen = forwarded_socket.spy_remote_env(monkeypatch, branch_delete_exec, "push")
        _sweep(repo, tmp_path)
        forwarded_socket.assert_forwarded(seen)

    def test_without_the_flag_no_remote_branch_is_touched(
        self, repo: Path, bare: Path, tmp_path: Path
    ) -> None:
        _pushed(repo, "feat", merge=True)
        report = _sweep(repo, tmp_path, remote=False)
        assert report.deleted == ("feat",)
        assert report.deleted_remote == ()
        assert "feat" in _remote_branches(bare)

    def test_a_merged_remote_branch_is_deleted_with_its_local_copy(
        self, repo: Path, bare: Path, tmp_path: Path
    ) -> None:
        _pushed(repo, "feat", merge=True)
        report = _sweep(repo, tmp_path)
        assert report.deleted == ("feat",)
        assert report.deleted_remote == ("origin/feat",)
        assert "feat" not in _remote_branches(bare)

    def test_a_patch_equivalent_remote_branch_is_kept(
        self, repo: Path, bare: Path, tmp_path: Path
    ) -> None:
        # Only ancestry proves a remote branch: a cherry-picked copy is another commit.
        _git(repo, "checkout", "-q", "-b", "picked")
        _commit(repo, "picked")
        _git(repo, "push", "--quiet", "origin", "picked")
        _git(repo, "checkout", "-q", "main")
        _commit(repo, "unrelated")
        _git(repo, "cherry-pick", "main..picked")
        _git(repo, "push", "--quiet", "origin", "main")
        report = _sweep(repo, tmp_path)
        assert report.deleted_remote == ()
        assert "picked" in _remote_branches(bare)

    def test_a_remote_only_merged_branch_is_deleted(
        self, repo: Path, bare: Path, tmp_path: Path
    ) -> None:
        _pushed(repo, "gone-local", merge=True, keep_local=False)
        report = _sweep(repo, tmp_path)
        assert report.deleted_remote == ("origin/gone-local",)
        assert "gone-local" not in _remote_branches(bare)

    def test_a_stale_tracking_ref_is_reported_as_gone_and_nothing_is_pushed(
        self, repo: Path, bare: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _pushed(repo, "stale-one", merge=True, keep_local=False)
        _git(bare, "branch", "-D", "stale-one")
        pushes: list[tuple[str, ...]] = []
        real = branch_cleanup.push_leased_deletes

        def spy(repo_: Path, remote: str, tips: dict[str, str]) -> tuple[list[str], list[str]]:
            pushes.append(tuple(tips))
            return real(repo_, remote, tips)

        monkeypatch.setattr(branch_cleanup, "push_leased_deletes", spy)
        report = _sweep(repo, tmp_path)
        assert report.deleted_remote == ()
        assert any(
            line.startswith("origin/stale-one: already gone from origin") for line in report.skipped
        )
        assert not any("stale-one" in names for names in pushes)

    def test_an_unmerged_remote_branch_is_kept(
        self, repo: Path, bare: Path, tmp_path: Path
    ) -> None:
        _pushed(repo, "novel", merge=False)
        report = _sweep(repo, tmp_path)
        assert report.deleted_remote == ()
        assert "novel" in _remote_branches(bare)

    def test_a_remote_tip_moved_since_the_fetch_is_kept(
        self, repo: Path, bare: Path, tmp_path: Path
    ) -> None:
        _pushed(repo, "feat", merge=True, keep_local=False)
        other = tmp_path / "other"
        _git(tmp_path, "clone", "--quiet", str(bare), str(other))
        _git(other, "checkout", "-q", "feat")
        _commit(other, "late")
        _git(other, "push", "--quiet", "origin", "feat")
        report = _sweep(repo, tmp_path)
        assert report.deleted_remote == ()
        assert "feat" in _remote_branches(bare)
        assert any("differs from its tracking ref" in line for line in report.skipped)

    def test_an_exempt_remote_branch_is_never_a_candidate(
        self, repo: Path, bare: Path, tmp_path: Path
    ) -> None:
        _pushed(repo, "users/joe", merge=True, keep_local=False)
        report = _sweep(repo, tmp_path)
        assert report.deleted_remote == ()
        assert "users/joe" in _remote_branches(bare)

    def test_dry_run_deletes_nothing_and_names_the_remote_branch(
        self, repo: Path, bare: Path, tmp_path: Path
    ) -> None:
        _pushed(repo, "feat", merge=True, keep_local=False)
        report = _sweep(repo, tmp_path, dry_run=True)
        (line,) = [c for c in report.commands if c.startswith("would delete remote origin/feat")]
        assert "proven merged into main" in line
        assert "feat" in _remote_branches(bare)


class TestRemoteRecovery:
    def test_the_remote_delete_reports_one_line_and_no_restore_command(
        self, repo: Path, bare: Path, tmp_path: Path
    ) -> None:
        tip = _pushed(repo, "gone-local", merge=True, keep_local=False)
        report = _sweep(repo, tmp_path)
        assert "gone-local" not in _remote_branches(bare)
        assert f"origin/gone-local at {tip[:12]}, held by origin/main" in report.commands
        assert not any("git push" in line or "git branch" in line for line in report.commands)

    def test_local_and_remote_each_get_a_report_line(
        self, repo: Path, bare: Path, tmp_path: Path
    ) -> None:
        tip = _pushed(repo, "feat", merge=True)
        report = _sweep(repo, tmp_path)
        assert f"feat at {tip[:12]}, held by origin/main" in report.commands
        assert f"origin/feat at {tip[:12]}, held by origin/main" in report.commands
        assert not any("git push" in line or "git branch" in line for line in report.commands)

    def test_render_names_the_deleted_remote_branches(self) -> None:
        text = "\n".join(render(CleanupReport(deleted_remote=("origin/a",))))
        assert re.search(r"Deleted remote branch\(es\): origin/a", text)
