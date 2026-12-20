"""Plan 00660 (GitHub #648): the daemon never creates a commit of CLAUDE.md.

One test group per row of the plan's table. Every path asserts the outcome AND
that no commit was made: ``HEAD`` and ``git rev-list --count HEAD`` are
unchanged afterwards.
"""

import logging
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import claude_md_injector as module
from claude_code_hooks_daemon.core.claude_md_injector import (
    ClaudeMdInjector,
    block_not_refreshed_reason,
    regenerate_refusal,
)
from claude_code_hooks_daemon.utils.git_repo import run_git

_OPEN_TAG = "<hooksdaemon>"
_SINGLE = BranchesConfig(mode="single-branch")


class _Stub:
    """Minimal handler contributing one guidance section."""

    name = "h"

    def get_claude_md(self) -> str | None:
        return "## H\n\nContent."

    def get_acceptance_tests(self) -> list[Any]:
        return []

    def get_rules(self) -> list[Any]:
        return []


def _git(path: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=path, capture_output=True, text=True, check=True
    ).stdout.strip()


def _repo(path: Path, branch: str = "main") -> Path:
    """A committed repository on ``branch`` whose CLAUDE.md holds no block."""
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", branch)
    for key, value in (
        ("user.email", "t@t"),
        ("user.name", "t"),
        ("commit.gpgsign", "false"),
    ):
        _git(path, "config", "--local", key, value)
    (path / "CLAUDE.md").write_text("# Project\n")
    _git(path, "add", "CLAUDE.md")
    _git(path, "commit", "-q", "-m", "Initial")
    return path


def _snapshot(path: Path) -> tuple[str, str]:
    return _git(path, "rev-parse", "HEAD"), _git(path, "rev-list", "--count", "HEAD")


def _has_block(path: Path) -> bool:
    return _OPEN_TAG in (path / "CLAUDE.md").read_text()


def _dirty(path: Path) -> bool:
    return _git(path, "status", "--porcelain", "CLAUDE.md") != ""


def _injector(
    path: Path, branches: BranchesConfig | None = None, on_request: bool = False
) -> ClaudeMdInjector:
    return ClaudeMdInjector(
        workspace_root=path,
        handlers=[_Stub()],
        branches=branches if branches is not None else BranchesConfig(),
        on_request=on_request,
    )


class TestHomeBranchFeatureMode:
    """Row 1: start-up reports, regenerate-docs is refused."""

    def test_start_up_writes_nothing_and_commits_nothing(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        before = _snapshot(repo)
        _injector(repo).inject()
        assert not _has_block(repo)
        assert not _dirty(repo)
        assert _snapshot(repo) == before

    def test_a_stale_block_is_reported_naming_a_work_branch(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        notices = _injector(repo).current_notices()
        stale = [n for n in notices if "stale on main" in n]
        assert stale
        assert "regenerate-docs" in stale[0]
        assert "work branch" in stale[0]
        assert "never commits" in stale[0]

    def test_regenerate_on_request_is_refused_with_the_same_guidance(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        repo = _repo(tmp_path)
        before = _snapshot(repo)
        with caplog.at_level(logging.WARNING):
            _injector(repo, on_request=True).inject()
        assert not _has_block(repo)
        assert _snapshot(repo) == before
        refusal = regenerate_refusal(repo, BranchesConfig())
        assert refusal is not None
        assert "work branch" in refusal
        assert "regenerate-docs" in refusal
        assert "work branch" in caplog.text

    def test_a_current_block_reports_nothing(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "work")
        _injector(repo).inject()
        _git(repo, "add", "CLAUDE.md")
        _git(repo, "commit", "-q", "-m", "session commit")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--ff-only", "work")
        assert _injector(repo).current_notices() == []


class TestHomeBranchSingleBranchMode:
    """Row 2: written, uncommitted."""

    def test_start_up_writes_uncommitted(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        before = _snapshot(repo)
        _injector(repo, _SINGLE).inject()
        assert _has_block(repo)
        assert _dirty(repo)
        assert _snapshot(repo) == before

    def test_regenerate_on_request_writes_uncommitted(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        before = _snapshot(repo)
        _injector(repo, _SINGLE, on_request=True).inject()
        assert _has_block(repo)
        assert _dirty(repo)
        assert _snapshot(repo) == before
        assert regenerate_refusal(repo, _SINGLE) is None

    def test_the_session_is_told_to_commit_it(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        injector = _injector(repo, _SINGLE)
        injector.inject()
        notices = injector.current_notices()
        assert any("left uncommitted" in n and "commit it" in n for n in notices)


class TestWorkBranch:
    """Row 3: written, uncommitted (previously refused)."""

    def test_start_up_writes_uncommitted(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "feature/x")
        before = _snapshot(repo)
        _injector(repo).inject()
        assert _has_block(repo)
        assert _dirty(repo)
        assert _snapshot(repo) == before

    def test_regenerate_on_request_writes_uncommitted(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "feature/x")
        before = _snapshot(repo)
        _injector(repo, on_request=True).inject()
        assert _has_block(repo)
        assert _dirty(repo)
        assert _snapshot(repo) == before
        assert regenerate_refusal(repo, BranchesConfig()) is None

    def test_a_first_install_is_written_but_never_added_or_committed(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "rm", "-q", "CLAUDE.md")
        _git(repo, "commit", "-q", "-m", "drop it")
        _git(repo, "checkout", "-q", "-b", "feature/x")
        before = _snapshot(repo)
        _injector(repo).inject()
        assert _has_block(repo)
        assert _git(repo, "ls-files", "CLAUDE.md") == ""
        assert _snapshot(repo) == before

    def test_the_session_is_told_the_block_was_left_uncommitted(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "feature/x")
        injector = _injector(repo)
        injector.inject()
        (notice,) = [n for n in injector.current_notices() if "uncommitted" in n]
        assert "feature/x" in notice
        assert "regenerated" in notice
        assert "do not revert" in notice

    def test_the_notice_clears_once_the_session_commits_it(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "feature/x")
        injector = _injector(repo)
        injector.inject()
        _git(repo, "add", "CLAUDE.md")
        _git(repo, "commit", "-q", "-m", "work")
        assert injector.current_notices() == []

    def test_a_block_the_daemon_did_not_write_earns_no_uncommitted_notice(
        self, tmp_path: Path
    ) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "feature/x")
        (repo / "CLAUDE.md").write_text("# Project\n\nhand edit\n")
        assert not any("uncommitted" in n for n in _injector(repo).current_notices())

    def test_stale_notices_do_not_carry_the_uncommitted_notice(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "feature/x")
        injector = _injector(repo)
        injector.inject()
        assert injector.stale_notices() == []


class TestUncommittedNoticeJudgesTheCheckoutNow:
    """Review finding 1 and 2: the notice follows HEAD, and only a real write earns it."""

    @staticmethod
    def _carried_home(tmp_path: Path, branches: BranchesConfig) -> tuple[Path, ClaudeMdInjector]:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "work")
        injector = _injector(repo, branches)
        injector.inject()
        _git(repo, "checkout", "-q", "main")
        return repo, injector

    @staticmethod
    def _uncommitted(injector: ClaudeMdInjector) -> list[str]:
        return [n for n in injector.current_notices() if "uncommitted" in n]

    def test_a_block_carried_onto_home_is_not_to_be_committed_there(self, tmp_path: Path) -> None:
        _repo_path, injector = self._carried_home(tmp_path, BranchesConfig())
        notices = self._uncommitted(injector)
        assert len(notices) == 1
        assert "regenerated on main" not in notices[0]
        assert "do NOT commit CLAUDE.md on main" in notices[0]
        assert "work branch" in notices[0]
        assert "restore" not in notices[0]
        assert "discard" not in notices[0]
        assert "git switch -" in notices[0]

    def test_a_carried_block_with_the_users_own_note_is_never_told_to_discard(
        self, tmp_path: Path
    ) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "work")
        injector = _injector(repo)
        injector.inject()
        with (repo / "CLAUDE.md").open("a") as handle:
            handle.write("\nmy own uncommitted note\n")
        _git(repo, "checkout", "-q", "main")
        (notice,) = self._uncommitted(injector)
        assert "restore" not in notice
        assert "Switch back" in notice

    def test_a_block_committed_then_a_hand_edit_on_home_earns_no_notice(
        self, tmp_path: Path
    ) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "work")
        injector = _injector(repo)
        injector.inject()
        _git(repo, "add", "CLAUDE.md")
        _git(repo, "commit", "-q", "-m", "block")
        _git(repo, "checkout", "-q", "main")
        with (repo / "CLAUDE.md").open("a") as handle:
            handle.write("\nmy own note on main\n")
        assert self._uncommitted(injector) == []

    def test_a_committed_block_later_hand_changed_earns_the_notice(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "work")
        injector = _injector(repo)
        injector.inject()
        _git(repo, "add", "CLAUDE.md")
        _git(repo, "commit", "-q", "-m", "block")
        path = repo / "CLAUDE.md"
        path.write_text(path.read_text().replace(_OPEN_TAG, f"{_OPEN_TAG}\nhand changed", 1))
        assert len(self._uncommitted(injector)) == 1

    def test_a_git_failure_gives_no_notice(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "work")
        injector = _injector(repo)
        injector.inject()
        # An unborn HEAD cannot be read: no notice, not a crash.
        _git(repo, "checkout", "-q", "--orphan", "fresh")
        _git(repo, "rm", "-q", "-f", "--cached", "CLAUDE.md")
        assert self._uncommitted(injector) == []

    def test_a_single_branch_home_is_told_to_commit_it(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        injector = _injector(repo, _SINGLE)
        injector.inject()
        (notice,) = self._uncommitted(injector)
        assert "commit it with your work, do not revert it" in notice

    def test_a_work_branch_is_told_to_commit_it(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "work")
        injector = _injector(repo)
        injector.inject()
        (notice,) = self._uncommitted(injector)
        assert "commit it with your work, do not revert it" in notice

    def test_a_detached_head_is_told_not_to_commit_it(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "work")
        injector = _injector(repo)
        injector.inject()
        _git(repo, "checkout", "-q", "--detach")
        (notice,) = self._uncommitted(injector)
        assert "do not commit it here" in notice

    def test_a_hand_edit_with_no_block_change_earns_no_notice(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "work")
        injector = _injector(repo)
        injector.inject()
        _git(repo, "add", "CLAUDE.md")
        _git(repo, "commit", "-q", "-m", "block")
        with (repo / "CLAUDE.md").open("a") as handle:
            handle.write("\nmy own note\n")
        injector.inject()
        assert self._uncommitted(injector) == []


class TestDetachedLinkedWorktree:
    """Review finding 5: HEAD is judged before the linked-worktree case."""

    def test_regenerate_in_a_detached_linked_worktree_is_refused(self, tmp_path: Path) -> None:
        linked = TestLinkedWorktree.linked(tmp_path)
        _git(linked, "checkout", "-q", "--detach")
        before = _snapshot(linked)
        assert regenerate_refusal(linked, BranchesConfig()) is not None
        _injector(linked, on_request=True).inject()
        assert not _has_block(linked)
        assert _snapshot(linked) == before


class TestLinkedWorktree:
    """Row 4: start-up leaves it alone; regenerate-docs writes uncommitted."""

    @staticmethod
    def linked(tmp_path: Path) -> Path:
        main = _repo(tmp_path / "main")
        linked = tmp_path / "linked"
        _git(main, "worktree", "add", "-q", str(linked), "-b", "wt")
        return linked

    def test_start_up_leaves_it_alone(self, tmp_path: Path) -> None:
        linked = self.linked(tmp_path)
        before = _snapshot(linked)
        _injector(linked).inject()
        assert not _has_block(linked)
        assert _snapshot(linked) == before

    def test_regenerate_on_request_writes_uncommitted(self, tmp_path: Path) -> None:
        linked = self.linked(tmp_path)
        before = _snapshot(linked)
        _injector(linked, on_request=True).inject()
        assert _has_block(linked)
        assert _dirty(linked)
        assert _snapshot(linked) == before
        assert regenerate_refusal(linked, BranchesConfig()) is None


class TestDetachedOrUnresolvedHome:
    """Row 5: start-up writes nothing, regenerate-docs is refused."""

    def test_detached_head(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "--detach")
        before = _snapshot(repo)
        _injector(repo, _SINGLE).inject()
        _injector(repo, _SINGLE, on_request=True).inject()
        assert not _has_block(repo)
        assert _snapshot(repo) == before
        assert regenerate_refusal(repo, _SINGLE) is not None

    def test_home_that_cannot_be_resolved(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path, "trunk-like")
        _git(repo, "branch", "other")
        before = _snapshot(repo)
        _injector(repo).inject()
        _injector(repo, on_request=True).inject()
        assert not _has_block(repo)
        assert _snapshot(repo) == before
        assert regenerate_refusal(repo, BranchesConfig()) is not None


class TestNoGitRepository:
    def test_a_plain_directory_is_written(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE.md").write_text("# Project\n")
        _injector(tmp_path).inject()
        assert _has_block(tmp_path)
        assert regenerate_refusal(tmp_path, BranchesConfig()) is None


class TestHomeCommitIsDeprecated:
    """``branches.home_commit`` still loads and no longer has any effect."""

    @pytest.fixture(autouse=True)
    def _fresh_once_guard(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from claude_code_hooks_daemon.config import models

        monkeypatch.setattr(models, "_HOME_COMMIT_WARNED", False)

    @pytest.mark.parametrize("value", [True, False])
    def test_feature_mode_home_branch_behaves_the_same(self, tmp_path: Path, value: bool) -> None:
        repo = _repo(tmp_path)
        before = _snapshot(repo)
        _injector(repo, BranchesConfig(home_commit=value)).inject()
        assert not _has_block(repo)
        assert _snapshot(repo) == before

    @pytest.mark.parametrize("value", [True, False])
    def test_single_branch_home_still_writes(self, tmp_path: Path, value: bool) -> None:
        repo = _repo(tmp_path)
        _injector(repo, BranchesConfig(mode="single-branch", home_commit=value)).inject()
        assert _has_block(repo)

    def test_setting_it_logs_a_deprecation_notice(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            BranchesConfig(home_commit=False)
        assert "home_commit" in caplog.text
        assert "deprecated" in caplog.text

    def test_a_config_merged_with_the_defaults_logs_nothing(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """#782: the defaults dump carried home_commit, so every merged config 'set' it."""
        from claude_code_hooks_daemon.config.loader import ConfigLoader
        from claude_code_hooks_daemon.config.models import Config

        merged = ConfigLoader.merge_with_defaults({"version": Config().version})
        assert "home_commit" not in merged.get("branches", {})
        with caplog.at_level(logging.WARNING):
            Config.model_validate(merged)
        assert "home_commit" not in caplog.text

    def test_a_project_that_sets_it_is_still_told_after_the_merge(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        from claude_code_hooks_daemon.config.loader import ConfigLoader
        from claude_code_hooks_daemon.config.models import Config

        raw = {"version": Config().version, "branches": {"home_commit": False}}
        with caplog.at_level(logging.WARNING):
            Config.model_validate(ConfigLoader.merge_with_defaults(raw))
        assert "home_commit is deprecated" in caplog.text

    def test_two_loads_log_the_deprecation_once(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        from claude_code_hooks_daemon.config.models import Config

        path = tmp_path / "hooks-daemon.yaml"
        path.write_text("version: '2.0'\nbranches:\n  home_commit: false\n")
        with caplog.at_level(logging.WARNING):
            Config.load(path)
            Config.load(path)
        assert caplog.text.count("home_commit") == 1

    def test_leaving_it_unset_logs_nothing(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING):
            BranchesConfig()
        assert "home_commit" not in caplog.text


class TestBlockNotRefreshedReason:
    def test_a_home_branch_in_feature_mode_is_a_reason_only_while_stale(
        self, tmp_path: Path
    ) -> None:
        repo = _repo(tmp_path)
        config = BranchesConfig()
        assert block_not_refreshed_reason(repo, config, lambda: False) is None
        reason = block_not_refreshed_reason(repo, config, lambda: True)
        assert reason is not None
        assert "work branch" in reason

    def test_a_home_branch_in_single_branch_mode_is_refreshed(self, tmp_path: Path) -> None:
        assert block_not_refreshed_reason(_repo(tmp_path), _SINGLE) is None

    def test_a_work_branch_is_refreshed(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "feature/x")
        assert block_not_refreshed_reason(repo, BranchesConfig()) is None

    def test_a_detached_head_is_a_reason(self, tmp_path: Path) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "--detach")
        assert block_not_refreshed_reason(repo, _SINGLE) is not None

    def test_a_linked_worktree_is_a_reason(self, tmp_path: Path) -> None:
        reason = block_not_refreshed_reason(TestLinkedWorktree.linked(tmp_path), None)
        assert reason is not None
        assert "worktree" in reason


class TestTheCommitPlumbingIsGone:
    def test_no_commit_entry_point_remains(self) -> None:
        assert not hasattr(ClaudeMdInjector, "_auto_commit_if_dirty")
        assert not hasattr(ClaudeMdInjector, "_commit_message")

    def test_no_git_commit_or_add_is_ever_run(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = _repo(tmp_path)
        _git(repo, "checkout", "-q", "-b", "feature/x")
        calls: list[tuple[str, ...]] = []
        real = run_git

        def spy(cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            calls.append(args)
            return real(cwd, *args, **kwargs)

        monkeypatch.setattr(module, "run_git", spy)
        _injector(repo).inject()
        assert calls
        assert not any(args[0] in ("commit", "add") for args in calls if args)
