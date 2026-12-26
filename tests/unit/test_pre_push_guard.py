"""The git pre-push hook that keeps the default branch merge-commit-only (Plan 00655 Task 2.6).

Every test runs real git against a bare remote: what matters is what ``git push``
does with the hook in place, so a mock would prove nothing.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from claude_code_hooks_daemon import pre_push_guard
from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import removed_branch_push
from claude_code_hooks_daemon.handlers.pre_tool_use.ancestry_preserving_merge import (
    AncestryPreservingMergeHandler,
)
from claude_code_hooks_daemon.pre_push_guard import (
    PRE_PUSH_REFUSED_EXIT,
    install_pre_push_hook,
)
from claude_code_hooks_daemon.version import __version__
from tests.support.git_fixtures import git_setup_timeout

_IDENTITY = ("user.email", "pre-push-tester@test.invalid"), ("user.name", "Pre Push Tester")
_ZERO = "0" * 40


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=check,
        timeout=git_setup_timeout(),
    )


def _commit(root: Path, relative: str, message: str) -> str:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{message}\n")
    _git(root, "add", relative)
    _git(root, "commit", "--quiet", "-m", message)
    return _git(root, "rev-parse", "HEAD").stdout.strip()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project on ``main`` whose ``origin`` is a bare repository it has pushed to."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(origin))
    root = tmp_path / "proj"
    root.mkdir()
    _git(root, "init", "--quiet", "-b", "main")
    for key, value in _IDENTITY:
        _git(root, "config", key, value)
    (root / ".gitignore").write_text("/bin/\n")
    _commit(root, "README.md", "init")
    _git(root, "remote", "add", "origin", str(origin))
    _git(root, "push", "--quiet", "-u", "origin", "main")
    return root


def _remote_main(root: Path) -> str:
    return _git(root, "rev-parse", "origin/main").stdout.strip()


def _line(local: str, remote_ref: str, remote_sha: str) -> str:
    return f"refs/heads/main {local} {remote_ref} {remote_sha}"


def _merge_topic(root: Path) -> None:
    _git(root, "checkout", "--quiet", "-b", "topic")
    _commit(root, "src/feature.py", "feature")
    _git(root, "checkout", "--quiet", "main")
    _git(root, "merge", "--quiet", "--no-ff", "-m", "Merge topic", "topic")


def test_a_branch_a_vote_removed_is_warned_about_and_pushed(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[Path] = []

    def notes(_lines: object, ledger: Path) -> tuple[str, ...]:
        seen.append(ledger)
        return ("it was removed",)

    monkeypatch.setattr(removed_branch_push, "returned_branch_notes", notes)
    tip = _remote_main(project)
    code = pre_push_guard.run_pre_push_guard(project, [_line(tip, "refs/heads/old", "0" * 40)])
    assert code == 0
    assert "WARNING: it was removed" in capsys.readouterr().err
    assert seen == [project / BranchesConfig().reject.ledger_path]


class TestPublishStampedPlansOrdering:
    """Plan 00649: publishing the plans branch never displaces the landing verdict."""

    def test_a_crash_while_publishing_cannot_skip_a_refusal(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def crash(*_args: object) -> None:
            raise RuntimeError("publishing crashed")

        monkeypatch.setattr(pre_push_guard, "_publish_stamped_plans", crash)
        base = _remote_main(project)
        tip = _commit(project, "src/direct.py", "direct")
        code = pre_push_guard.run_pre_push_guard(project, [_line(tip, "refs/heads/main", base)])
        assert code == PRE_PUSH_REFUSED_EXIT

    def test_a_refused_push_publishes_nothing(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        published: list[object] = []
        monkeypatch.setattr(
            pre_push_guard, "_publish_stamped_plans", lambda *args: published.append(args)
        )
        base = _remote_main(project)
        tip = _commit(project, "src/direct.py", "direct")
        pre_push_guard.run_pre_push_guard(project, [_line(tip, "refs/heads/main", base)])
        assert published == []

    def test_an_allowed_push_publishes(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        published: list[object] = []
        monkeypatch.setattr(
            pre_push_guard, "_publish_stamped_plans", lambda *args: published.append(args)
        )
        _merge_topic(project)
        tip = _git(project, "rev-parse", "HEAD").stdout.strip()
        code = pre_push_guard.run_pre_push_guard(
            project, [_line(tip, "refs/heads/main", _remote_main(project))]
        )
        assert code == 0
        assert len(published) == 1


class TestPrePushCommits:
    def test_direct_commit_to_default_is_found(self, project: Path) -> None:
        base = _remote_main(project)
        tip = _commit(project, "src/direct.py", "direct")
        found = AncestryPreservingMergeHandler().pre_push_commits(
            project, [_line(tip, "refs/heads/main", base)]
        )
        assert [commit.sha for commit in found] == [tip]
        assert not found[0].base_unknown

    def test_merge_commit_is_allowed(self, project: Path) -> None:
        base = _remote_main(project)
        _merge_topic(project)
        tip = _git(project, "rev-parse", "HEAD").stdout.strip()
        handler = AncestryPreservingMergeHandler()
        assert handler.pre_push_commits(project, [_line(tip, "refs/heads/main", base)]) == []

    def test_plan_only_commit_is_allowed(self, project: Path) -> None:
        base = _remote_main(project)
        tip = _commit(project, "CLAUDE/Plan/00001-x/PLAN.md", "plan")
        handler = AncestryPreservingMergeHandler()
        assert handler.pre_push_commits(project, [_line(tip, "refs/heads/main", base)]) == []

    def test_other_remote_ref_is_ignored(self, project: Path) -> None:
        tip = _commit(project, "src/direct.py", "direct")
        handler = AncestryPreservingMergeHandler()
        assert handler.pre_push_commits(project, [_line(tip, "refs/heads/topic", _ZERO)]) == []

    def test_delete_is_ignored(self, project: Path) -> None:
        handler = AncestryPreservingMergeHandler()
        line = f"(delete) {_ZERO} refs/heads/main {_remote_main(project)}"
        assert handler.pre_push_commits(project, [line]) == []

    def test_unknown_remote_sha_is_reported_as_a_moved_remote(self, project: Path) -> None:
        tip = _commit(project, "src/direct.py", "direct")
        report = AncestryPreservingMergeHandler().pre_push_finding(
            project, [_line(tip, "refs/heads/main", "1" * 40)]
        )
        assert report is not None
        assert "The remote's main has moved" in report
        assert "git fetch" in report
        assert tip[:7] not in report

    def test_creating_the_default_branch_on_the_remote_is_allowed(self, project: Path) -> None:
        tip = _commit(project, "src/direct.py", "direct")
        handler = AncestryPreservingMergeHandler()
        assert handler.pre_push_finding(project, [_line(tip, "refs/heads/main", _ZERO)]) is None

    def test_a_direct_commit_finding_lists_the_commit(self, project: Path) -> None:
        base = _remote_main(project)
        tip = _commit(project, "src/direct.py", "direct")
        report = AncestryPreservingMergeHandler().pre_push_finding(
            project, [_line(tip, "refs/heads/main", base)]
        )
        assert report is not None
        assert tip[:7] in report

    def test_allow_direct_commits_finds_nothing(self, project: Path) -> None:
        base = _remote_main(project)
        tip = _commit(project, "src/direct.py", "direct")
        handler = AncestryPreservingMergeHandler()
        handler._allow_direct_commits = True
        assert handler.pre_push_commits(project, [_line(tip, "refs/heads/main", base)]) == []

    def test_blank_and_malformed_lines_are_ignored(self, project: Path) -> None:
        handler = AncestryPreservingMergeHandler()
        assert handler.pre_push_commits(project, ["", "too few words"]) == []


def _relanded_by_cherry_pick(root: Path) -> str:
    """A topic's commit cherry-picked onto a merge branch merged --no-ff into main."""
    _git(root, "checkout", "--quiet", "-b", "topic")
    original = _commit(root, "src/feature.py", "feature")
    _git(root, "checkout", "--quiet", "-b", "main-merge-branch", "main")
    _git(root, "cherry-pick", "-x", "topic")
    _git(root, "checkout", "--quiet", "main")
    _git(root, "merge", "--quiet", "--no-ff", "-m", "Merge main-merge-branch", "main-merge-branch")
    return original


class TestPrePushRelandings:
    """Plan 00655 Task 2.7: a topic re-landed under new commit ids is refused."""

    def _finding(self, root: Path, base: str, handler: AncestryPreservingMergeHandler) -> str:
        tip = _git(root, "rev-parse", "HEAD").stdout.strip()
        return handler.pre_push_finding(root, [_line(tip, "refs/heads/main", base)]) or ""

    def test_cherry_picked_copy_behind_a_merge_is_refused(self, project: Path) -> None:
        base = _remote_main(project)
        original = _relanded_by_cherry_pick(project)
        finding = self._finding(project, base, AncestryPreservingMergeHandler())
        assert "R-GIT-PUSH-RELANDED-TOPIC" in finding
        assert f"re-lands {original[:12]} from topic" in finding

    def test_rebased_copy_merged_while_the_original_exists_is_refused(self, project: Path) -> None:
        base = _remote_main(project)
        _git(project, "checkout", "--quiet", "-b", "topic")
        original = _commit(project, "src/feature.py", "feature")
        _git(project, "push", "--quiet", "origin", "topic")
        _git(project, "checkout", "--quiet", "main")
        _commit(project, "CLAUDE/Plan/00001-x/PLAN.md", "plan")
        _git(project, "checkout", "--quiet", "-b", "topic-v2", "topic")
        _git(project, "rebase", "--quiet", "main")
        _git(project, "checkout", "--quiet", "main")
        _git(project, "merge", "--quiet", "--no-ff", "-m", "Merge topic-v2", "topic-v2")
        finding = self._finding(project, base, AncestryPreservingMergeHandler())
        assert f"re-lands {original[:12]} from topic" in finding

    def test_own_topic_rebased_then_merged_with_its_remote_copy_stale_is_allowed(
        self, project: Path
    ) -> None:
        """Review finding S1: origin/topic holds the pre-rebase commit of the topic that lands."""
        _git(project, "checkout", "--quiet", "-b", "topic")
        _commit(project, "src/feature.py", "feature")
        _git(project, "push", "--quiet", "origin", "topic")
        _git(project, "checkout", "--quiet", "main")
        _commit(project, "CLAUDE/Plan/00001-x/PLAN.md", "plan")
        _git(project, "push", "--quiet", "origin", "main")
        base = _remote_main(project)
        _git(project, "checkout", "--quiet", "topic")
        _git(project, "rebase", "--quiet", "main")
        _git(project, "checkout", "--quiet", "main")
        _git(project, "merge", "--quiet", "--no-ff", "-m", "Merge topic", "topic")
        assert self._finding(project, base, AncestryPreservingMergeHandler()) == ""

    def test_stacked_branch_on_a_rebased_topic_is_allowed_with_a_warning(
        self, project: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Review finding S2: the push lands A correctly; B only needs rebasing."""
        _git(project, "checkout", "--quiet", "-b", "a")
        _commit(project, "src/a.py", "a work")
        _git(project, "checkout", "--quiet", "-b", "b")
        _commit(project, "src/b.py", "b work")
        _git(project, "checkout", "--quiet", "main")
        _commit(project, "src/other.py", "main moved on")
        _git(project, "push", "--quiet", "origin", "main")
        base = _remote_main(project)
        _git(project, "checkout", "--quiet", "a")
        _git(project, "rebase", "--quiet", "main")
        _git(project, "checkout", "--quiet", "main")
        _git(project, "merge", "--quiet", "--no-ff", "-m", "Merge a", "a")
        assert self._finding(project, base, AncestryPreservingMergeHandler()) == ""
        tip = _git(project, "rev-parse", "HEAD").stdout.strip()
        code = pre_push_guard.run_pre_push_guard(project, [_line(tip, "refs/heads/main", base)])
        assert code == 0
        stderr = capsys.readouterr().err
        assert "b carries a stale copy" in stderr
        assert "rebase b onto main" in stderr

    def test_merged_topic_then_a_revert_is_allowed(self, project: Path) -> None:
        _merge_topic(project)
        _git(project, "push", "--quiet", "origin", "main")
        base = _remote_main(project)
        _git(project, "checkout", "--quiet", "-b", "undo")
        _git(project, "revert", "--no-edit", "topic")
        _git(project, "checkout", "--quiet", "main")
        _git(project, "merge", "--quiet", "--no-ff", "-m", "Merge undo", "undo")
        assert self._finding(project, base, AncestryPreservingMergeHandler()) == ""

    def test_allow_direct_commits_still_refuses_a_copy(self, project: Path) -> None:
        base = _remote_main(project)
        _relanded_by_cherry_pick(project)
        handler = AncestryPreservingMergeHandler()
        handler._allow_direct_commits = True
        assert "R-GIT-PUSH-RELANDED-TOPIC" in self._finding(project, base, handler)


class TestInstall:
    def test_installs_an_executable_hook(self, project: Path) -> None:
        assert install_pre_push_hook(project) == "installed"
        hook = project / ".git" / "hooks" / "pre-push"
        assert os.access(hook, os.X_OK)
        assert install_pre_push_hook(project) == "present"

    def test_existing_hook_is_chained_not_replaced(self, project: Path) -> None:
        hooks = project / ".git" / "hooks"
        existing = hooks / "pre-push"
        existing.write_text("#!/bin/sh\nexit 0\n")
        assert install_pre_push_hook(project) == "installed"
        assert (hooks / "pre-push.local").read_text() == "#!/bin/sh\nexit 0\n"

    def test_existing_hook_and_chained_hook_is_left_alone(self, project: Path) -> None:
        hooks = project / ".git" / "hooks"
        (hooks / "pre-push").write_text("#!/bin/sh\nexit 0\n")
        (hooks / "pre-push.local").write_text("#!/bin/sh\nexit 0\n")
        assert install_pre_push_hook(project) == "manual"
        assert (hooks / "pre-push").read_text() == "#!/bin/sh\nexit 0\n"

    def test_shared_hooks_path_is_never_written(self, project: Path, tmp_path: Path) -> None:
        shared = tmp_path / "shared-hooks"
        _git(project, "config", "core.hooksPath", str(shared))
        assert install_pre_push_hook(project) == "manual"
        assert not shared.exists()

    def test_not_a_repository_is_manual(self, tmp_path: Path) -> None:
        assert install_pre_push_hook(tmp_path) == "manual"


def _install_launcher(root: Path, body: str) -> None:
    launcher = root / "bin" / "hooks-daemon"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text(body)
    launcher.chmod(0o755)


def _real_launcher(root: Path) -> None:
    """A launcher that runs this test's own daemon CLI, as ``bin/hooks-daemon`` would."""
    _install_launcher(
        root, f'#!/bin/sh\nexec "{sys.executable}" -m claude_code_hooks_daemon.daemon.cli "$@"\n'
    )


def _push(root: Path) -> subprocess.CompletedProcess[str]:
    return _git(root, "push", "origin", "main", check=False)


class TestRealPush:
    def test_first_push_to_an_empty_remote_is_allowed(self, project: Path, tmp_path: Path) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        fresh = tmp_path / "fresh.git"
        _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(fresh))
        _git(project, "remote", "add", "fresh", str(fresh))
        _commit(project, "src/direct.py", "direct")
        result = _git(project, "push", "fresh", "main", check=False)
        assert result.returncode == 0, result.stderr

    def test_push_over_an_unfetched_remote_move_is_refused(
        self, project: Path, tmp_path: Path
    ) -> None:
        other = tmp_path / "other"
        _git(tmp_path, "clone", "--quiet", str(tmp_path / "origin.git"), str(other))
        for key, value in _IDENTITY:
            _git(other, "config", key, value)
        _commit(other, "src/elsewhere.py", "elsewhere")
        _git(other, "push", "--quiet", "origin", "main")
        install_pre_push_hook(project)
        _real_launcher(project)
        _merge_topic(project)
        result = _git(project, "push", "--force", "origin", "main", check=False)
        assert result.returncode != 0
        assert "The remote's main has moved" in result.stderr

    def test_direct_commit_push_is_refused(self, project: Path) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        tip = _commit(project, "src/direct.py", "direct")
        result = _push(project)
        assert result.returncode != 0
        assert tip[:7] in result.stderr
        assert _git(project, "ls-remote", "origin", "main").stdout.split()[0] != tip

    def test_a_refused_direct_push_names_single_branch_mode(self, project: Path) -> None:
        """Issue #918: a repository that never uses pull requests is pointed at its setting."""
        install_pre_push_hook(project)
        _real_launcher(project)
        _commit(project, "src/direct.py", "direct")
        result = _push(project)
        assert result.returncode != 0
        assert "branches.mode: single-branch" in result.stderr
        assert "the owner can set" in result.stderr

    def test_merge_push_is_allowed(self, project: Path) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        _merge_topic(project)
        result = _push(project)
        assert result.returncode == 0, result.stderr

    def test_plan_only_push_is_allowed(self, project: Path) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        _commit(project, "CLAUDE/Plan/00001-x/PLAN.md", "plan")
        result = _push(project)
        assert result.returncode == 0, result.stderr

    def test_cherry_picked_landing_push_is_refused(self, project: Path) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        _relanded_by_cherry_pick(project)
        result = _push(project)
        assert result.returncode != 0
        assert "re-lands" in result.stderr
        assert "merge topic instead" in result.stderr

    def test_topic_branch_push_is_allowed(self, project: Path) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        _git(project, "checkout", "--quiet", "-b", "topic")
        _commit(project, "src/topic.py", "topic")
        result = _git(project, "push", "origin", "topic", check=False)
        assert result.returncode == 0, result.stderr

    def test_disabled_handler_allows(self, project: Path) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        config = project / ".claude" / "hooks-daemon.yaml"
        config.parent.mkdir()
        config.write_text(
            "version: '2.0'\nhandlers:\n  pre_tool_use:\n"
            "    ancestry_preserving_merge:\n      enabled: false\n"
        )
        _commit(project, "src/direct.py", "direct")
        result = _push(project)
        assert result.returncode == 0, result.stderr

    def test_a_warn_mode_option_does_not_soften_the_refusal(self, project: Path) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        config = project / ".claude" / "hooks-daemon.yaml"
        config.parent.mkdir()
        config.write_text(
            "version: '2.0'\nhandlers:\n  pre_tool_use:\n"
            "    ancestry_preserving_merge:\n      options:\n        mode: warn\n"
        )
        tip = _commit(project, "src/direct.py", "direct")
        result = _push(project)
        assert result.returncode != 0, result.stderr
        assert tip[:7] in result.stderr

    def test_failing_chained_hook_aborts_and_sees_stdin(self, project: Path) -> None:
        hooks = project / ".git" / "hooks"
        (hooks / "pre-push").write_text(
            '#!/bin/sh\ncat > "$PWD/chained-stdin"\necho "$@" > "$PWD/chained-args"\nexit 7\n'
        )
        (hooks / "pre-push").chmod(0o755)
        install_pre_push_hook(project)
        _real_launcher(project)
        _merge_topic(project)
        result = _push(project)
        assert result.returncode != 0
        assert "refs/heads/main" in (project / "chained-stdin").read_text()
        assert (project / "chained-args").read_text().startswith("origin ")

    def test_passing_chained_hook_lets_the_guard_run(self, project: Path) -> None:
        hooks = project / ".git" / "hooks"
        (hooks / "pre-push").write_text('#!/bin/sh\ntouch "$PWD/chained-ran"\n')
        (hooks / "pre-push").chmod(0o755)
        install_pre_push_hook(project)
        _real_launcher(project)
        _commit(project, "src/direct.py", "direct")
        result = _push(project)
        assert (project / "chained-ran").is_file()
        assert result.returncode != 0

    def test_no_launcher_fails_open_with_a_warning(self, project: Path) -> None:
        install_pre_push_hook(project)
        _commit(project, "src/direct.py", "direct")
        result = _push(project)
        assert result.returncode == 0, result.stderr
        assert "landing check was skipped" in result.stderr

    def test_broken_launcher_fails_open_with_a_warning(self, project: Path) -> None:
        install_pre_push_hook(project)
        _install_launcher(project, "#!/bin/sh\necho broken >&2\nexit 1\n")
        _commit(project, "src/direct.py", "direct")
        result = _push(project)
        assert result.returncode == 0, result.stderr
        assert "landing check was skipped" in result.stderr


def _daemon_hook_text(body: str, version: str | None = None) -> str:
    """A hook as a daemon writes its header, with ``body`` after it (and a version line)."""
    header = pre_push_guard._HOOK_TEXT.split("\n")[:2]
    lines = [*header, f"# hooks-daemon version: {version}"] if version else header
    return "\n".join(lines) + "\n" + body


_NO_VENV_LAUNCHER = "#!/bin/sh\necho 'resolve_venv: no usable venv found' >&2\nexit 5\n"


def _linked_worktree(project: Path, tmp_path: Path) -> Path:
    """A linked worktree on ``topic`` carrying one direct commit, pushed from nowhere yet."""
    worktree = tmp_path / "wt"
    _git(project, "worktree", "add", "--quiet", "-b", "topic", str(worktree))
    _commit(worktree, "src/direct.py", "direct")
    return worktree


def _push_topic_to_main(worktree: Path) -> subprocess.CompletedProcess[str]:
    return _git(worktree, "push", "origin", "topic:main", check=False)


class TestLinkedWorktreeWithoutOwnVenv:
    def test_main_checkouts_daemon_judges_the_worktrees_push(
        self, project: Path, tmp_path: Path
    ) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        worktree = _linked_worktree(project, tmp_path)
        _install_launcher(worktree, _NO_VENV_LAUNCHER)
        tip = _git(worktree, "rev-parse", "HEAD").stdout.strip()
        result = _push_topic_to_main(worktree)
        assert result.returncode != 0
        assert tip[:7] in result.stderr
        assert "was skipped" not in result.stderr
        assert _git(project, "ls-remote", "origin", "main").stdout.split()[0] != tip

    def test_worktree_without_any_launcher_uses_the_main_checkouts(
        self, project: Path, tmp_path: Path
    ) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        worktree = _linked_worktree(project, tmp_path)
        result = _push_topic_to_main(worktree)
        assert result.returncode != 0
        assert "was skipped" not in result.stderr

    def test_a_clean_worktree_push_is_allowed_by_the_main_checkouts_daemon(
        self, project: Path, tmp_path: Path
    ) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        worktree = _linked_worktree(project, tmp_path)
        _install_launcher(worktree, _NO_VENV_LAUNCHER)
        result = _git(worktree, "push", "origin", "topic", check=False)
        assert result.returncode == 0, result.stderr
        assert "was skipped" not in result.stderr

    def test_no_venv_in_either_checkout_warns_and_allows(
        self, project: Path, tmp_path: Path
    ) -> None:
        install_pre_push_hook(project)
        _install_launcher(project, _NO_VENV_LAUNCHER)
        worktree = _linked_worktree(project, tmp_path)
        _install_launcher(worktree, _NO_VENV_LAUNCHER)
        result = _push_topic_to_main(worktree)
        assert result.returncode == 0, result.stderr
        assert "landing check was skipped" in result.stderr

    def test_no_launcher_anywhere_warns_and_allows(self, project: Path, tmp_path: Path) -> None:
        install_pre_push_hook(project)
        worktree = _linked_worktree(project, tmp_path)
        result = _push_topic_to_main(worktree)
        assert result.returncode == 0, result.stderr
        assert "landing check was skipped" in result.stderr

    def test_a_broken_main_launcher_is_not_asked_when_the_worktree_has_a_working_one(
        self, project: Path, tmp_path: Path
    ) -> None:
        install_pre_push_hook(project)
        _install_launcher(project, '#!/bin/sh\ntouch "$0.ran"\nexit 1\n')
        worktree = _linked_worktree(project, tmp_path)
        _real_launcher(worktree)
        result = _push_topic_to_main(worktree)
        assert result.returncode != 0
        assert not (project / "bin" / "hooks-daemon.ran").exists()

    def test_a_broken_worktree_launcher_does_not_fall_through(
        self, project: Path, tmp_path: Path
    ) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        worktree = _linked_worktree(project, tmp_path)
        _install_launcher(worktree, "#!/bin/sh\necho broken >&2\nexit 1\n")
        result = _push_topic_to_main(worktree)
        assert result.returncode == 0, result.stderr
        assert "landing check was skipped" in result.stderr
        assert "broken" in result.stderr

    def test_a_hook_without_a_version_is_refreshed_with_one(self, project: Path) -> None:
        hook = project / ".git" / "hooks" / "pre-push"
        hook.write_text(_daemon_hook_text("exit 0\n"))
        assert install_pre_push_hook(project) == "installed"
        assert "git-common-dir" in hook.read_text()
        assert f"# hooks-daemon version: {__version__}\n" in hook.read_text()
        assert install_pre_push_hook(project) == "present"

    def test_an_older_daemons_hook_is_refreshed(self, project: Path) -> None:
        hook = project / ".git" / "hooks" / "pre-push"
        hook.write_text(_daemon_hook_text("exit 0\n", version="0.0.1"))
        assert install_pre_push_hook(project) == "installed"
        assert f"# hooks-daemon version: {__version__}\n" in hook.read_text()

    def test_a_newer_daemons_hook_is_not_downgraded(self, project: Path) -> None:
        hook = project / ".git" / "hooks" / "pre-push"
        newer = _daemon_hook_text("exit 0\n", version="999.0.0")
        hook.write_text(newer)
        assert install_pre_push_hook(project) == "present"
        assert hook.read_text() == newer

    def test_a_user_hook_that_mentions_the_marker_is_untouched(self, project: Path) -> None:
        hook = project / ".git" / "hooks" / "pre-push"
        mine = "#!/bin/sh\necho 'see # hooks-daemon pre-push for the daemon check'\nexit 0\n"
        hook.write_text(mine)
        assert install_pre_push_hook(project) == "present"
        assert hook.read_text() == mine
        assert not (hook.parent / "pre-push.local").exists()

    def test_the_hook_is_replaced_atomically(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        hook = project / ".git" / "hooks" / "pre-push"
        hook.write_text(_daemon_hook_text("exit 0\n", version="0.0.1"))
        replaced: list[tuple[str, str]] = []
        real_replace = os.replace

        def spy(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> None:
            replaced.append((str(source), str(target)))
            assert os.access(source, os.X_OK)
            real_replace(source, target)

        monkeypatch.setattr(pre_push_guard.os, "replace", spy)
        assert install_pre_push_hook(project) == "installed"
        assert [target for _, target in replaced] == [str(hook)]
        assert (
            sorted(path.name for path in hook.parent.iterdir() if path.name.startswith(".")) == []
        )
        assert os.access(hook, os.X_OK)

    def test_an_inherited_tried_variable_does_not_skip_the_worktrees_launcher(
        self, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        install_pre_push_hook(project)
        worktree = _linked_worktree(project, tmp_path)
        _real_launcher(worktree)
        monkeypatch.setenv("TRIED", "1")
        result = _push_topic_to_main(worktree)
        assert result.returncode != 0
        assert "was skipped" not in result.stderr


class TestFallbackHidesTheFirstLaunchersNoVenvError:
    """Issue #917: a push the main checkout judged must not read as a failed check."""

    def test_an_allowed_push_judged_by_the_main_checkout_shows_no_venv_error(
        self, project: Path, tmp_path: Path
    ) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        worktree = _linked_worktree(project, tmp_path)
        _install_launcher(worktree, _NO_VENV_LAUNCHER)
        result = _git(worktree, "push", "origin", "topic", check=False)
        assert result.returncode == 0, result.stderr
        assert "no usable venv" not in result.stderr

    def test_a_refused_push_judged_by_the_main_checkout_shows_no_venv_error(
        self, project: Path, tmp_path: Path
    ) -> None:
        install_pre_push_hook(project)
        _real_launcher(project)
        worktree = _linked_worktree(project, tmp_path)
        _install_launcher(worktree, _NO_VENV_LAUNCHER)
        tip = _git(worktree, "rev-parse", "HEAD").stdout.strip()
        result = _push_topic_to_main(worktree)
        assert result.returncode != 0
        assert tip[:7] in result.stderr
        assert "no usable venv" not in result.stderr

    def test_no_venv_in_either_checkout_still_shows_the_launchers_error(
        self, project: Path, tmp_path: Path
    ) -> None:
        """When nothing judged the push, the reason it was not judged stays visible."""
        install_pre_push_hook(project)
        _install_launcher(project, _NO_VENV_LAUNCHER)
        worktree = _linked_worktree(project, tmp_path)
        _install_launcher(worktree, _NO_VENV_LAUNCHER)
        result = _push_topic_to_main(worktree)
        assert result.returncode == 0, result.stderr
        assert "no usable venv" in result.stderr
        assert "landing check was skipped" in result.stderr

    def test_with_no_temp_file_stderr_streams_and_the_push_still_fails_open(
        self, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """mktemp failing must never block a push: the hook falls back to streaming."""
        install_pre_push_hook(project)
        _install_launcher(project, _NO_VENV_LAUNCHER)
        worktree = _linked_worktree(project, tmp_path)
        _install_launcher(worktree, _NO_VENV_LAUNCHER)
        monkeypatch.setenv("TMPDIR", str(tmp_path / "no-such-dir"))
        result = _push_topic_to_main(worktree)
        assert result.returncode == 0, result.stderr
        assert "no usable venv" in result.stderr
        assert "landing check was skipped" in result.stderr


class TestRepair:
    def test_repair_installs_and_reports(
        self, project: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from claude_code_hooks_daemon.daemon.cli import _repair_pre_push_hook

        _repair_pre_push_hook(project)
        assert "pre-push hook: installed" in capsys.readouterr().out
        assert (project / ".git" / "hooks" / "pre-push").is_file()

    def test_repair_reports_a_write_failure(
        self, project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.daemon.cli import _repair_pre_push_hook

        def refuse(_root: Path) -> str:
            raise PermissionError("read-only hooks directory")

        monkeypatch.setattr(pre_push_guard, "install_pre_push_hook", refuse)
        _repair_pre_push_hook(project)
        assert "read-only hooks directory" in capsys.readouterr().out


class TestGuardExitCodes:
    def test_refused_exit_is_distinct_from_a_crash(self) -> None:
        assert PRE_PUSH_REFUSED_EXIT not in (0, 1, 2)

    def test_unreadable_config_cannot_judge(self, project: Path) -> None:
        config = project / ".claude" / "hooks-daemon.yaml"
        config.parent.mkdir()
        config.write_text("handlers: [not, a, mapping\n")
        code = pre_push_guard.run_pre_push_guard(project, ["x"])
        assert code not in (0, PRE_PUSH_REFUSED_EXIT)
