"""A done worktree on a detached HEAD is cleaned after a stored notice (GitHub #1155).

The hygiene line counted it and no step ever looked at it. It is taken only inside the main
checkout's folder, only when no ignored file outside its scratch would be lost, and only a day
after the line first named it. An agent's worktree is cleaned as before.
"""

import json
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import branch_hygiene_runner
from claude_code_hooks_daemon.core.branch_handover import WHOLE_LINES, HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner, sweep_handed_over
from claude_code_hooks_daemon.core.detached_worktrees import (
    NOTICE_FILENAME,
    NOTICE_SECONDS,
    PendingNotice,
    start_days,
)
from claude_code_hooks_daemon.core.idle_agent_worktrees import reap_idle_agent_worktrees
from claude_code_hooks_daemon.core.scratch_ttl_runner import TtlRunResult
from claude_code_hooks_daemon.core.whole_worktree_reap import count_reapable
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from tests.unit.core.test_idle_agent_worktrees import CONFIG, _git, _idle, _ignore_untracked, repo

__all__ = ["repo"]

#: Past the quiet hour and the 24 hours a fresh worktree is spared.
FIRST = time.time() + 30 * 3600
DUE = FIRST + NOTICE_SECONDS + 1


def _tree(repo: Path, name: str = "gate-check") -> Path:
    tree = repo / "untracked" / "worktrees" / name
    _git(repo, "worktree", "add", "-q", "--detach", str(tree), "main")
    return tree


def _sweep(
    repo: Path, now: float, cwds: Callable[[], dict[int, Path]] = _idle, default: str = "main"
) -> HandoverRemoval:
    return reap_idle_agent_worktrees(
        repo, CONFIG, default, keep=frozenset(), process_cwds=cwds, now=now
    )


def _run(
    repo: Path, now: float, cwds: Callable[[], dict[int, Path]] = _idle, default: str = "main"
) -> HandoverRemoval:
    """A sweep whose line is shown at once."""
    removal = _sweep(repo, now, cwds, default)
    start_days(removal.named, now)
    return removal


@pytest.fixture(autouse=True)
def _ignored(repo: Path) -> None:
    _ignore_untracked(repo)


class TestTheNotice:
    def test_it_is_named_first_and_taken_a_day_later(self, repo: Path) -> None:
        tree = _tree(repo)
        first = _run(repo, FIRST)
        assert first.worktrees == ()
        assert [notice.path for notice in first.noticed] == [tree]
        summary = first.summary()
        assert summary is not None
        assert str(tree) in summary
        assert "git worktree lock" in summary

        early = _run(repo, DUE - 3600)
        assert early.worktrees == ()
        assert early.noticed == ()
        assert early.summary() is None

        assert _run(repo, DUE).worktrees == (tree,)
        assert not tree.exists()

    def test_a_line_nobody_was_shown_starts_no_day(self, repo: Path) -> None:
        tree = _tree(repo)
        _sweep(repo, FIRST)
        late = _sweep(repo, DUE)
        assert late.worktrees == ()
        assert [notice.path for notice in late.noticed] == [tree]

    def test_only_the_worktrees_the_line_names_start_their_day(self, repo: Path) -> None:
        trees = [_tree(repo, f"done-{number}") for number in range(WHOLE_LINES + 2)]
        first = _run(repo, FIRST)
        summary = first.summary() or ""
        named = {tree for tree in trees if str(tree) in summary}
        assert len(named) == WHOLE_LINES
        assert "2 more" in summary

        second = _run(repo, DUE)
        assert set(second.worktrees) == named
        assert {notice.path for notice in second.named} == set(trees) - named
        assert set(_run(repo, DUE + NOTICE_SECONDS + 1).worktrees) == set(trees) - named

    def test_a_new_worktree_at_the_same_path_gets_its_own_notice(self, repo: Path) -> None:
        tree = _tree(repo)
        _run(repo, FIRST)
        _git(repo, "worktree", "remove", str(tree))
        _tree(repo)
        assert _run(repo, DUE).worktrees == ()
        assert tree.exists()

    @pytest.mark.parametrize("content", ["not json", "[]", '{"worktrees": 3}'])
    def test_an_unreadable_record_starts_the_day_again(self, repo: Path, content: str) -> None:
        tree = _tree(repo)
        _run(repo, FIRST)
        (get_untracked_dir(repo) / NOTICE_FILENAME).write_text(content, encoding="utf-8")
        again = _run(repo, DUE)
        assert (again.worktrees, len(again.noticed)) == ((), 1)
        assert tree.exists()

    def test_the_record_drops_a_worktree_that_is_gone(self, repo: Path) -> None:
        tree = _tree(repo)
        _tree(repo, "other")
        _run(repo, FIRST)
        _git(repo, "worktree", "remove", str(tree))
        _run(repo, FIRST + 60)
        record = json.loads((get_untracked_dir(repo) / NOTICE_FILENAME).read_text("utf-8"))
        assert [Path(name).name for name in record["worktrees"]] == ["other"]


class TestWhatStays:
    """Each is judged twice, a day apart, so the notice is not what keeps it."""

    def _kept(self, repo: Path, tree: Path, *, cwds: Callable[[], dict[int, Path]] = _idle) -> str:
        _run(repo, FIRST, cwds)
        removal = _run(repo, DUE, cwds)
        assert removal.worktrees == ()
        assert removal.noticed == ()
        assert tree.exists()
        return "\n".join(line for line in removal.kept if str(tree) in line)

    def test_one_with_an_ignored_file_outside_its_scratch(self, repo: Path) -> None:
        (repo / ".git" / "info" / "exclude").write_text("untracked/\nlocal.db\n", "utf-8")
        tree = _tree(repo)
        (tree / "local.db").write_text("only copy\n", encoding="utf-8")
        assert "local.db" in self._kept(repo, tree)

    def test_one_with_an_ignored_report_beside_its_scratch(self, repo: Path) -> None:
        tree = _tree(repo)
        (tree / "untracked" / "scratch").mkdir(parents=True)
        (tree / "untracked" / "scratch" / "note.md").write_text("note\n", encoding="utf-8")
        (tree / "untracked" / "report.txt").write_text("only copy\n", encoding="utf-8")
        assert "untracked/report.txt" in self._kept(repo, tree)

    def test_one_with_an_untracked_file(self, repo: Path) -> None:
        tree = _tree(repo)
        (tree / "new.txt").write_text("work\n", encoding="utf-8")
        assert "new.txt" in self._kept(repo, tree)

    def test_one_with_a_commit_of_its_own(self, repo: Path) -> None:
        tree = _tree(repo)
        _git(tree, "commit", "-q", "--allow-empty", "-m", "own work")
        assert "not held by the default" in self._kept(repo, tree)

    def test_one_whose_reflog_alone_holds_a_commit(self, repo: Path) -> None:
        tree = _tree(repo)
        _git(tree, "commit", "-q", "--allow-empty", "-m", "own work")
        _git(tree, "checkout", "-q", "--detach", "main")
        assert "reflog" in self._kept(repo, tree)

    def test_one_a_process_works_in(self, repo: Path) -> None:
        tree = _tree(repo)
        assert self._kept(repo, tree, cwds=lambda: {42: tree})

    def test_one_that_is_locked(self, repo: Path) -> None:
        tree = _tree(repo)
        _git(repo, "worktree", "lock", str(tree))
        assert "locked" in self._kept(repo, tree)

    def test_one_outside_the_checkouts_folder(self, repo: Path, tmp_path: Path) -> None:
        tree = tmp_path / "gate-check"
        _git(repo, "worktree", "add", "-q", "--detach", str(tree), "main")
        line = self._kept(repo, tree)
        assert "outside the repository folder" in line
        assert "--only" in line

    def test_one_that_belongs_to_the_other_side_of_a_shared_checkout(self, repo: Path) -> None:
        tree = _tree(repo)
        # Git's record names the worktree by the path the other side knows it under.
        (repo / ".git" / "worktrees" / tree.name / "gitdir").write_text(
            f"/other-side-root/repo/untracked/worktrees/{tree.name}/.git\n", encoding="utf-8"
        )
        for now in (FIRST, DUE):
            removal = _run(repo, now)
            assert (removal.worktrees, removal.noticed) == ((), ())
        assert (tree / ".git").is_file()
        assert (repo / ".git" / "worktrees" / tree.name).is_dir()

    def test_the_one_the_session_is_in(self, repo: Path) -> None:
        tree = _tree(repo)
        _run(tree, FIRST)
        assert _run(tree, DUE).worktrees == ()
        assert tree.exists()

    def test_one_on_a_branch_is_left_to_the_step_for_merged_branches(self, repo: Path) -> None:
        tree = repo / "untracked" / "worktrees" / "gate-check"
        _git(repo, "worktree", "add", "-q", "-b", "topic", str(tree), "main")
        removal = _run(repo, FIRST)
        assert (removal.worktrees, removal.noticed, removal.kept) == ((), (), ())
        assert tree not in removal.looked

    def test_any_when_the_live_remote_cannot_be_read(self, repo: Path) -> None:
        tree = _tree(repo)
        _run(repo, FIRST)
        _git(repo, "remote", "set-url", "origin", str(repo / "absent.git"))
        assert _run(repo, DUE).worktrees == ()
        assert tree.exists()

    def test_one_used_within_the_last_hour(self, repo: Path) -> None:
        tree = _tree(repo)
        removal = _run(repo, time.time())
        assert (removal.worktrees, removal.noticed) == ((), ())
        assert tree.exists()


def test_its_scratch_moves_and_is_kept_a_day(repo: Path) -> None:
    tree = _tree(repo)
    (tree / "untracked" / "scratch").mkdir(parents=True)
    (tree / "untracked" / "scratch" / "note.md").write_text("note\n", encoding="utf-8")
    _run(repo, FIRST)
    assert _run(repo, DUE).worktrees == (tree,)
    (note,) = (repo / "untracked" / "scratch" / "ttl-24h").glob("*-note.md")
    assert note.read_text(encoding="utf-8") == "note\n"


class TestTheHandOut:
    """The runner's line waits for the next prompt, which may come days later."""

    def _runner(self, removal: HandoverRemoval, wall: Callable[[], float]) -> HygieneRunner:
        ticks = iter(range(0, 10**9, 10**6))
        return HygieneRunner(
            sweep=lambda repo, config: removal,
            owner=lambda repo, config, session: HandoverRemoval(),
            scratch=lambda repo, session: TtlRunResult(),
            prune=lambda repo: (),
            record=lambda repo: None,
            reapable=lambda repo, config, skip: 0,
            start=lambda job: job(),
            clock=lambda: float(next(ticks)),
            wall=wall,
        )

    def test_the_day_starts_when_the_line_is_taken(self, repo: Path) -> None:
        tree = _tree(repo)
        shown = DUE + 5 * 3600
        runner = self._runner(_sweep(repo, FIRST), lambda: shown)
        runner.kick(repo, CONFIG)
        assert _sweep(repo, DUE).worktrees == ()

        assert str(tree) in (runner.take_report(repo) or "")

        assert _sweep(repo, shown + NOTICE_SECONDS - 60).worktrees == ()
        assert _sweep(repo, shown + NOTICE_SECONDS + 60).worktrees == (tree,)

    def test_a_worktree_named_again_is_said_again(self, repo: Path) -> None:
        _tree(repo)
        runner = self._runner(_sweep(repo, FIRST), lambda: FIRST)
        runner.kick(repo, CONFIG)
        first = runner.take_report(repo)
        runner.kick(repo, CONFIG)
        assert first is not None
        assert runner.take_report(repo) == first

    def test_a_notice_that_cannot_be_stored_starts_no_day(self, repo: Path, tmp_path: Path) -> None:
        tree = _tree(repo)
        blocked = tmp_path / "a-file"
        blocked.write_text("", encoding="utf-8")
        start_days((PendingNotice(tree, blocked / "below"),), FIRST)
        assert _sweep(repo, DUE).worktrees == ()


class TestTheNumber:
    def test_a_worktree_the_cleanup_looked_at_is_not_counted_again(self, repo: Path) -> None:
        tree = _tree(repo)
        assert count_reapable(repo, CONFIG, now_fn=lambda: FIRST) == 1
        looked = _run(repo, FIRST).looked
        assert looked == (tree,)
        assert count_reapable(repo, CONFIG, now_fn=lambda: FIRST, skip=looked) == 0

    def test_the_run_hands_the_count_what_the_sweep_looked_at(self, tmp_path: Path) -> None:
        seen: list[tuple[Path, ...]] = []

        def count(_repo: Path, _config: object, skip: tuple[Path, ...]) -> int:
            seen.append(skip)
            return 0

        runner = HygieneRunner(
            sweep=lambda repo, config: HandoverRemoval(looked=(tmp_path / "one",)),
            owner=lambda repo, config, session: HandoverRemoval(),
            scratch=lambda repo, session: TtlRunResult(),
            prune=lambda repo: (),
            record=lambda repo: None,
            reapable=count,
            start=lambda job: job(),
            clock=lambda: 0.0,
        )
        runner.kick(tmp_path, CONFIG)
        assert seen == [(tmp_path / "one",)]

    def test_the_sweep_passes_on_the_notice_and_what_it_looked_at(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        notice = PendingNotice(repo / "one", repo)
        idle = HandoverRemoval(noticed=(notice,), looked=(repo / "one",))
        monkeypatch.setattr(
            branch_hygiene_runner, "reap_idle_agent_worktrees", lambda *_a, **_k: idle
        )
        found = sweep_handed_over(repo, CONFIG, lambda _repo: frozenset())
        assert (found.noticed, found.looked) == (idle.noticed, idle.looked)
