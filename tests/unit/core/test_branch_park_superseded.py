"""A park that claims a branch is superseded names the superseding ref and proves it (Plan 00665, D3)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.branch_park import BranchParkError, park_branch
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_branch_park
from tests.conftest import HERMETIC_GIT_EMAIL
from tests.support.git_fixtures import git_setup_timeout


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def _commit(repo: Path, name: str) -> None:
    (repo / f"{name}.txt").write_text(name)
    _git(repo, "add", f"{name}.txt")
    _git(repo, "commit", "-q", "-m", name)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """``main`` plus ``old`` (one commit) and ``newer`` (contains ``old``)."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", HERMETIC_GIT_EMAIL)
    _git(root, "config", "user.name", "Tess")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "checkout", "-q", "-b", "old")
    _commit(root, "old")
    _git(root, "checkout", "-q", "-b", "newer")
    _commit(root, "newer")
    _git(root, "checkout", "-q", "-b", "unrelated", "main")
    _commit(root, "unrelated")
    _git(root, "checkout", "-q", "main")
    (root / ".claude" / "hooks-daemon").mkdir(parents=True)
    return root


class TestSupersededReason:
    def test_free_text_superseded_without_a_ref_is_refused(self, repo: Path) -> None:
        with pytest.raises(BranchParkError, match="--superseded-by"):
            park_branch(repo, "old", reason="superseded by the new work", remote="origin")
        assert "Parked-Reason" not in _git(repo, "log", "-1", "--format=%B", "old")

    def test_a_ref_that_contains_the_branch_is_accepted(self, repo: Path) -> None:
        result = park_branch(
            repo, "old", reason="Superseded by newer", remote="origin", superseded_by="newer"
        )
        assert result.sha == _git(repo, "rev-parse", "old")
        assert "Parked-Reason: Superseded by newer" in _git(repo, "log", "-1", "--format=%B", "old")

    def test_the_branch_itself_is_not_its_own_superseding_ref(self, repo: Path) -> None:
        before = _git(repo, "rev-parse", "old")
        for ref in ("old", "refs/heads/old", "origin/old", "refs/remotes/origin/old"):
            with pytest.raises(BranchParkError, match="is the branch itself"):
                park_branch(repo, "old", reason="superseded", remote="origin", superseded_by=ref)
        assert _git(repo, "rev-parse", "old") == before

    def test_a_ref_at_the_branch_tip_is_refused(self, repo: Path) -> None:
        _git(repo, "branch", "same", "old")
        _git(repo, "tag", "at-tip", "old")
        for ref in ("same", "at-tip"):
            with pytest.raises(BranchParkError, match="own history"):
                park_branch(repo, "old", reason="superseded", remote="origin", superseded_by=ref)

    def test_head_on_the_branch_is_refused(self, repo: Path) -> None:
        _git(repo, "checkout", "-q", "old")
        with pytest.raises(BranchParkError, match="own history"):
            park_branch(repo, "old", reason="superseded", remote="origin", superseded_by="HEAD")

    def test_a_ref_at_the_content_tip_of_a_parked_branch_is_refused(self, repo: Path) -> None:
        _git(repo, "tag", "content", "old")
        park_branch(repo, "old", reason="waiting", remote="origin")
        with pytest.raises(BranchParkError, match="own history"):
            park_branch(repo, "old", reason="superseded", remote="origin", superseded_by="content")

    def test_a_ref_that_does_not_contain_the_branch_is_refused_with_the_reason(
        self, repo: Path
    ) -> None:
        before = _git(repo, "rev-parse", "old")
        with pytest.raises(BranchParkError, match="not contained in unrelated"):
            park_branch(
                repo, "old", reason="superseded", remote="origin", superseded_by="unrelated"
            )
        assert _git(repo, "rev-parse", "old") == before

    def test_a_ref_that_does_not_exist_is_refused(self, repo: Path) -> None:
        with pytest.raises(BranchParkError, match="no such ref"):
            park_branch(repo, "old", reason="superseded", remote="origin", superseded_by="ghost")

    def test_park_commits_on_the_branch_do_not_defeat_the_proof(self, repo: Path) -> None:
        park_branch(repo, "old", reason="waiting", remote="origin")
        park_branch(repo, "old", reason="superseded", remote="origin", superseded_by="newer")
        assert "Parked-Reason: superseded" in _git(repo, "log", "-1", "--format=%B", "old")

    def test_a_generic_empty_commit_above_the_superseding_ref_is_accepted(self, repo: Path) -> None:
        _git(repo, "checkout", "-q", "old")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "start over")
        _git(repo, "checkout", "-q", "main")
        park_branch(repo, "old", reason="superseded", remote="origin", superseded_by="newer")
        assert "Parked-Reason: superseded" in _git(repo, "log", "-1", "--format=%B", "old")

    def test_a_content_commit_above_the_superseding_ref_is_refused(self, repo: Path) -> None:
        _git(repo, "checkout", "-q", "old")
        _commit(repo, "extra")
        _git(repo, "checkout", "-q", "main")
        before = _git(repo, "rev-parse", "old")
        with pytest.raises(BranchParkError, match="not contained in newer"):
            park_branch(repo, "old", reason="superseded", remote="origin", superseded_by="newer")
        assert _git(repo, "rev-parse", "old") == before

    def test_a_reason_that_does_not_claim_supersession_needs_no_ref(self, repo: Path) -> None:
        park_branch(repo, "old", reason="waiting for review", remote="origin")
        assert "Parked-Reason: waiting for review" in _git(repo, "log", "-1", "--format=%B", "old")

    def test_clear_needs_no_ref(self, repo: Path) -> None:
        park_branch(repo, "old", reason="waiting", remote="origin")
        park_branch(repo, "old", reason=None, remote="origin", clear=True)
        assert "Unparked:" in _git(repo, "log", "-1", "--format=%B", "old")


class TestCli:
    def _run(self, repo: Path, *argv: str) -> int:
        args = build_parser().parse_args(
            ["--project-root", str(repo), "branch-park", "old", "--no-push", *argv]
        )
        args.project_root = repo
        return cmd_branch_park(args)

    def test_refusal_is_exit_one_with_the_reason(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert self._run(repo, "--reason", "superseded") == 1
        assert "--superseded-by" in capsys.readouterr().err

    def test_the_flag_reaches_the_proof(self, repo: Path) -> None:
        assert self._run(repo, "--reason", "superseded", "--superseded-by", "newer") == 0
