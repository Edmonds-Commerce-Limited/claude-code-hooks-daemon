"""The automatic cleanup removes a done worktree whole, whatever ignored files it holds (Plan 00665).

Every automatic route (the handed-over branches, the idle agent worktrees, the merged-branch
sweep) calls the same whole-worktree reap that ``worktree-reap --reap --whole`` runs, one
worktree at a time and with every one of its checks. The line that reports a removal says what
was deleted and where the scratch went; a worktree that only has to wait is named beforehand
with the same warning. Real repositories, nothing mocks git.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_cleanup import CleanupReport, clean_sweep, render
from claude_code_hooks_daemon.core.branch_handover import (
    HandoverRemoval,
    handed_over,
    remove_handed_over,
)
from claude_code_hooks_daemon.core.idle_agent_worktrees import reap_idle_agent_worktrees
from claude_code_hooks_daemon.core.whole_worktree_reap import AutomaticWholeReap, OpenFiles
from claude_code_hooks_daemon.utils.work_queue import WORK_QUEUE_FILENAME, add_record
from tests.support.done_worktree import (
    add_done_worktree,
    git,
    git_environment,
    make_repo,
    write,
)

CONFIG = BranchesConfig(default="main")
#: Seconds since the last write in an aged worktree: past the quiet period and both graces.
AGED = 30 * 3600.0
SETTINGS = ".ansible/local.env"
CACHE = "__pycache__/m.pyc"
NOTE = "untracked/scratch/note.md"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    git_environment(monkeypatch, tmp_path)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    made = make_repo(tmp_path)
    git(made, "remote", "set-head", "origin", "main")
    return made


def _age(tree: Path, seconds: float = AGED) -> None:
    """Every stamp in and about ``tree`` reads ``seconds`` old."""
    then = time.time() - seconds
    admin = Path(git(tree, "rev-parse", "--absolute-git-dir").strip())
    for root in (admin, tree):
        for current, directories, files in os.walk(root, topdown=False):
            for name in (*files, *directories):
                os.utime(Path(current) / name, (then, then), follow_symlinks=False)
        os.utime(root, (then, then))


def _done(repo: Path, name: str, path: Path, *, aged: bool = True) -> Path:
    """A merged, pushed worktree holding a cache, a settings file and a scratch note."""
    tree = add_done_worktree(repo, name, path=path, tracked=f"{name}.txt")
    for relative in (CACHE, SETTINGS, NOTE):
        write(tree / relative, f"{relative}\n")
    if aged:
        _age(tree)
    return tree


def _nobody() -> dict[int, Path]:
    return {1: Path("/elsewhere")}


def _free(_name: str, _tree: Path | None) -> None:
    return None


def _handover(repo: Path, tree: Path) -> HandoverRemoval:
    found = handed_over(repo, CONFIG, "main")
    return remove_handed_over(repo, CONFIG, "main", found, live_check=_free)


def _idle(repo: Path, tree: Path) -> HandoverRemoval:
    return reap_idle_agent_worktrees(repo, CONFIG, "main", keep=(), process_cwds=_nobody)


def _sweep(repo: Path, tree: Path) -> CleanupReport:
    return clean_sweep(repo, CONFIG, dry_run=False, live_check=_free)


#: Route -> (where its worktree sits, the call, the text it reports).
_ROUTES: dict[str, tuple[str, Callable[[Path, Path], HandoverRemoval | CleanupReport]]] = {
    "handover": ("untracked/worktrees/feature-1", _handover),
    "idle": (".claude/worktrees/agent-1", _idle),
    "sweep": ("untracked/worktrees/feature-1", _sweep),
}


def _said(result: HandoverRemoval | CleanupReport) -> str:
    """What the route tells its reader, as one text."""
    if isinstance(result, HandoverRemoval):
        return result.summary() or ""
    return "\n".join(render(result))


def _run(repo: Path, route: str, *, aged: bool = True) -> tuple[Path, str]:
    where, call = _ROUTES[route]
    path = repo / where
    tree = _done(repo, path.name, path, aged=aged)
    return tree, _said(call(repo, tree))


@pytest.mark.parametrize("route", sorted(_ROUTES))
class TestEveryAutomaticRoute:
    def test_a_done_worktree_goes_whole_and_its_scratch_is_kept_a_day(
        self, repo: Path, route: str
    ) -> None:
        tree, said = _run(repo, route)

        assert not tree.exists(), said
        kept = list((repo / "untracked" / "scratch" / "ttl-24h").glob("*-note.md"))
        assert [each.read_text(encoding="utf-8") for each in kept] == [f"{NOTE}\n"]

    def test_the_report_says_what_was_deleted_and_where_the_scratch_went(
        self, repo: Path, route: str
    ) -> None:
        tree, said = _run(repo, route)

        assert tree.name in said
        assert "2 ignored files removed with the worktree" in said
        assert "1 scratch entry moved to untracked/scratch/ttl-24h/" in said

    def test_the_merged_branch_goes_too(self, repo: Path, route: str) -> None:
        tree, said = _run(repo, route)
        # The idle route removes worktrees; the handed-over route that follows it deletes branches.
        if route == "idle":
            _handover(repo, tree)
        assert git(repo, "branch", "--list", tree.name).strip() == "", said

    def test_one_written_to_in_the_last_hour_waits_with_its_branch_and_a_warning(
        self, repo: Path, route: str
    ) -> None:
        """The branch stays, or no later run would find the worktree."""
        where, call = _ROUTES[route]
        path = repo / where
        tree = _done(repo, path.name, path)
        write(tree / CACHE, "just rebuilt\n")

        said = _said(call(repo, tree))

        assert (tree / SETTINGS).is_file()
        assert (tree / NOTE).is_file()
        assert git(tree, "branch", "--show-current").strip() == tree.name
        assert tree.name in said
        assert "git-ignored files" in said
        assert "copy out" in said

    def test_a_commit_only_its_own_history_holds_is_pinned_and_named(
        self, repo: Path, route: str
    ) -> None:
        """An amend leaves the first commit in the worktree's history alone."""
        where, call = _ROUTES[route]
        path = repo / where
        git(repo, "worktree", "add", "-b", path.name, str(path))
        write(path / "work.txt")
        git(path, "add", "work.txt")
        git(path, "commit", "-m", "First try")
        first = git(path, "rev-parse", "HEAD").strip()
        git(path, "commit", "--amend", "-m", "Second try")
        git(repo, "merge", "--ff-only", path.name)
        git(repo, "push", "--quiet", "origin", "main")
        _age(path)

        said = _said(call(repo, path))

        assert not path.exists(), said
        assert git(repo, "rev-parse", f"refs/reaped/{path.name}/1").strip() == first
        assert first[:12] in said

    def test_an_untracked_file_keeps_it(self, repo: Path, route: str) -> None:
        where, call = _ROUTES[route]
        path = repo / where
        tree = _done(repo, path.name, path)
        write(tree / "new-work.txt")
        _age(tree)

        call(repo, tree)

        assert (tree / "new-work.txt").is_file()
        assert (tree / SETTINGS).is_file()

    def test_nothing_is_printed(
        self, repo: Path, route: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The routes run inside a hook's process, whose stdout is the hook's answer."""
        _run(repo, route)
        assert capsys.readouterr().out == ""


class TestTwoWorktreesInOneRun:
    @pytest.mark.parametrize("route", ["handover", "idle"])
    def test_scratch_of_the_same_name_is_kept_from_both(self, repo: Path, route: str) -> None:
        """One clock serves the whole run, so both notes ask for the same stamped name."""
        where, call = _ROUTES[route]
        paths = [(repo / where).with_name(f"{Path(where).name}{end}") for end in ("a", "b")]
        for path in paths:
            tree = _done(repo, path.name, path)
            write(tree / NOTE, f"from {path.name}\n")
            _age(tree)

        said = _said(call(repo, paths[0]))

        assert not any(path.exists() for path in paths), said
        kept = (repo / "untracked" / "scratch" / "ttl-24h").iterdir()
        texts = sorted(each.read_text(encoding="utf-8") for each in kept)
        assert texts == [f"from {path.name}\n" for path in paths]

    def test_the_summary_promises_no_fixed_wait(self) -> None:
        """A worktree can wait on a lock, a fetch or a day's grace, not only on the hour."""
        said = HandoverRemoval(waiting=(Path("/repo/wt"),)).summary() or ""
        assert "once nothing uses them and their wait has passed" in said
        assert "hour (" not in said


class TestThePreview:
    def test_a_dry_run_names_the_worktree_and_warns_and_changes_nothing(self, repo: Path) -> None:
        path = repo / "untracked" / "worktrees" / "feature-1"
        tree = _done(repo, path.name, path)

        report = clean_sweep(repo, CONFIG, dry_run=True, live_check=_free)

        said = _said(report)
        assert f"would remove the worktree {tree}" in said
        assert "git-ignored files" in said
        assert "copy out" in said
        assert ".ansible/" in said, "what would be deleted is named"
        assert (tree / SETTINGS).is_file()
        assert (tree / NOTE).is_file()

    def test_a_dry_run_offers_nothing_the_reap_would_refuse(self, repo: Path) -> None:
        path = repo / "untracked" / "worktrees" / "feature-1"
        tree = _done(repo, path.name, path)
        write(tree / CACHE, "just rebuilt\n")

        report = clean_sweep(repo, CONFIG, dry_run=True, live_check=_free)

        assert "would remove" not in _said(report)
        assert any("quiet period" in line for line in report.skipped)


class TestTheAutomaticReapItself:
    def _reaper(self, repo: Path, **seams: object) -> AutomaticWholeReap:
        values: dict[str, object] = {
            "process_cwds": _nobody,
            "open_files_fn": OpenFiles,
            **seams,
        }
        return AutomaticWholeReap(repo, CONFIG, "main", **values)  # type-checked by its callers

    def test_only_the_named_worktree_is_reaped(self, repo: Path) -> None:
        first = _done(repo, "feature-1", repo / "untracked" / "worktrees" / "feature-1")
        second = _done(repo, "feature-2", repo / "untracked" / "worktrees" / "feature-2")

        outcome = self._reaper(repo).reap(first)

        assert outcome.removed, outcome.line
        assert not first.exists()
        assert (second / NOTE).is_file()

    def test_one_a_process_has_a_file_open_in_waits(self, repo: Path) -> None:
        tree = _done(repo, "feature-1", repo / "untracked" / "worktrees" / "feature-1")
        held = OpenFiles(paths={77: (tree / SETTINGS,)}, names={77: "editor"})

        outcome = self._reaper(repo, open_files_fn=lambda: held).reap(tree)

        assert not outcome.removed
        assert outcome.waits
        assert "in use" in outcome.line
        assert tree.is_dir()

    def test_a_refusal_no_wait_can_lift_does_not_say_it_waits(self, repo: Path) -> None:
        tree = _done(repo, "feature-1", repo / "untracked" / "worktrees" / "feature-1")
        write(tree / "new-work.txt")
        _age(tree)

        outcome = self._reaper(repo).reap(tree)

        assert not outcome.removed
        assert not outcome.waits
        assert "new-work.txt" in outcome.line

    def test_the_repository_it_runs_for_is_never_reaped(self, repo: Path) -> None:
        """A daemon serving a linked worktree must not remove its own project."""
        tree = _done(repo, "feature-1", repo / "untracked" / "worktrees" / "feature-1")

        outcome = self._reaper(tree).reap(tree)

        assert not outcome.removed
        assert tree.is_dir()

    def test_a_path_git_does_not_list_is_refused(self, repo: Path, tmp_path: Path) -> None:
        stranger = tmp_path / "stranger"
        write(stranger / "file.txt")

        outcome = self._reaper(repo).reap(stranger)

        assert not outcome.removed
        assert (stranger / "file.txt").is_file()

    @pytest.mark.parametrize("ref", ["refs/rewritten/x", "refs/worktree/keep"])
    def test_a_commit_only_a_per_worktree_ref_holds_keeps_it(self, repo: Path, ref: str) -> None:
        """The pins cover the HEAD reflog, not these refs, and the removal deletes them."""
        tree = _done(repo, "feature-1", repo / "untracked" / "worktrees" / "feature-1")
        only = git(tree, "commit-tree", "-p", "HEAD", "-m", "only here", "HEAD^{tree}").strip()
        git(tree, "update-ref", ref, only)
        _age(tree)

        outcome = self._reaper(repo).reap(tree)

        assert not outcome.removed, outcome.line
        assert git(tree, "rev-parse", ref).strip() == only
        assert (tree / NOTE).is_file(), "nothing is moved before every check has passed"

    def test_judging_moves_and_removes_nothing(self, repo: Path) -> None:
        tree = _done(repo, "feature-1", repo / "untracked" / "worktrees" / "feature-1")

        outcome = self._reaper(repo).judge(tree)

        assert outcome.reapable
        assert not outcome.removed
        assert (tree / NOTE).is_file()

    def test_a_running_agent_recorded_in_an_installed_project_keeps_it(self, repo: Path) -> None:
        """An installed project's records are under ``.claude/hooks-daemon/untracked/``."""
        tree = _done(repo, "feature-1", repo / "untracked" / "worktrees" / "feature-1")
        records = repo / ".claude" / "hooks-daemon" / "untracked"
        records.mkdir(parents=True)
        add_record(
            records / WORK_QUEUE_FILENAME,
            "agent",
            worktree=str(tree),
            branch="feature-1",
            brief="b",
            brief_file=None,
            last_sha="",
            now=1.0,
        )

        outcome = self._reaper(repo).reap(tree)

        assert not outcome.removed
        assert "running work-queue agent" in outcome.line
        assert tree.is_dir()
