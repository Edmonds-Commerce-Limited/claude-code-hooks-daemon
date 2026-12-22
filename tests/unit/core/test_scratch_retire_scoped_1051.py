"""Retire judges the named entries and what can protect them, not the whole scratch root (#1051).

``scratch retire`` used to classify every entry of the scratch root, each repository's git
state included, to judge one file: a root of several hundred entries took over a minute. The
named entries are judged in full; every other entry is walked only for the git pointers that
could lead into them. These tests hold three things: no other entry is judged, every
protection still applies to a named entry, and the verdict equals the whole-root one.
"""

from __future__ import annotations

import dataclasses
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import scratch_repos, scratch_sweep
from claude_code_hooks_daemon.core.scratch_apply import ScratchSources, project_config
from claude_code_hooks_daemon.core.scratch_retire import (
    RetireResult,
    held_description,
    judge_scratch_root,
    retire_entries,
)
from claude_code_hooks_daemon.core.scratch_sweep import EntryRow, pending_verdict
from claude_code_hooks_daemon.core.scratch_verdict import Verdict
from tests.support.scratch_tree import GitProject, build_git_project, commit_file

_SESSION = "s-20200101T000000Z-aaaaaaaa"
_SIBLING = "s-20190101T000000Z-cccccccc"
_CWD = Path("/elsewhere")


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


def _retire(
    gp: GitProject, *entries: str, cwds: dict[int, Path] | None = None, dry_run: bool = True
) -> RetireResult:
    return retire_entries(
        gp.project,
        gp.tree.root / _SESSION,
        list(entries),
        dry_run=dry_run,
        process_cwds=lambda: cwds or {1: _CWD},
    )


def _text(result: RetireResult, entry: str) -> str:
    return next(line.text for line in result.lines if line.entry == entry)


class TestNoOtherEntryIsJudged:
    def _plant_siblings(self, gp: GitProject) -> None:
        gp.clone(f"{_SIBLING}/repo")
        gp.clone(f"{_SESSION}/neighbour-repo")
        gp.tree.file(f"{_SIBLING}/other.log", b"noise\n")
        gp.tree.file(f"{_SESSION}/neighbour.log", b"noise\n")
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")

    def test_only_the_named_entry_is_judged(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._plant_siblings(gp)
        judged: list[tuple[str, str]] = []
        original = scratch_sweep._judge_entry

        def counting(
            root: Path, resolved_root: Path, relative_root: Any, name: str, *a: Any
        ) -> Any:
            judged.append((root.name, name))
            return original(root, resolved_root, relative_root, name, *a)

        monkeypatch.setattr(scratch_sweep, "_judge_entry", counting)

        result = _retire(gp, "done.log")

        assert "would retire" in _text(result, "done.log")
        assert judged == [(_SESSION, "done.log")]

    def test_no_repository_but_the_named_entrys_is_classified(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._plant_siblings(gp)
        classified: list[tuple[str, str]] = []
        original = scratch_repos.classify_entry

        def counting(root: Path, name: str, **kwargs: Any) -> Any:
            classified.append((root.name, name))
            return original(root, name, **kwargs)

        monkeypatch.setattr(scratch_sweep, "classify_entry", counting)

        _retire(gp, "done.log")

        assert all(entry == (_SESSION, "done.log") for entry in classified), classified

    def test_a_named_repository_is_still_classified(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._plant_siblings(gp)
        clone = gp.clone(f"{_SESSION}/repo")
        commit_file(clone, "new.txt", "unpushed\n")

        result = _retire(gp, "repo")

        assert "refused" in _text(result, "repo")


class TestEveryProtectionStillAppliesToTheNamedEntry:
    def test_a_sibling_sessions_repository_pointing_into_it(self, gp: GitProject) -> None:
        gp.tree.file(f"{_SESSION}/store/HEAD", b"ref: refs/heads/main\n")
        gp.tree.git_marker(f"{_SIBLING}/wt", gitdir=str(gp.tree.root / _SESSION / "store"))

        result = _retire(gp, "store")

        assert result.refused
        assert "depends on" in _text(result, "store")

    def test_a_sibling_entry_of_the_same_session_pointing_into_it(self, gp: GitProject) -> None:
        gp.tree.file(f"{_SESSION}/store/HEAD", b"ref: refs/heads/main\n")
        gp.tree.git_marker(f"{_SESSION}/wt", gitdir=str(gp.tree.root / _SESSION / "store"))

        result = _retire(gp, "store")

        assert result.refused
        assert "depends on" in _text(result, "store")

    def test_an_unreadable_pointer_in_a_sibling_session_refuses_it(self, gp: GitProject) -> None:
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")
        gp.tree.file(f"{_SIBLING}/wt/.git", b"gitdir: one\ngitdir: two\n")

        result = _retire(gp, "done.log")

        assert result.refused
        assert "pointer" in _text(result, "done.log")

    def test_a_tracked_file_naming_the_session_directory(self, gp: GitProject) -> None:
        commit_file(gp.project, "docs/ref.md", f"see untracked/scratch/{_SESSION}/\n")
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")

        result = _retire(gp, "done.log")

        assert result.refused

    def test_a_sibling_sessions_keep_marker_does_not_hold_it(self, gp: GitProject) -> None:
        gp.tree.file(f"{_SIBLING}/.scratch-keep", b"keep\n")
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")

        result = _retire(gp, "done.log")

        assert not result.refused

    def test_a_sibling_session_is_refused_as_not_the_callers_own(self, gp: GitProject) -> None:
        gp.tree.file(f"{_SIBLING}/other.log", b"noise\n")

        result = _retire(gp, str(gp.tree.root / _SIBLING / "other.log"))

        assert result.refused
        assert (gp.tree.root / _SIBLING / "other.log").exists()


def _plain(gp: GitProject) -> None:
    gp.tree.file(f"{_SESSION}/subject/a.log", b"noise\n")


def _kept(gp: GitProject) -> None:
    gp.tree.file(f"{_SESSION}/subject/a.log", b"noise\n")
    gp.tree.file(f"{_SESSION}/subject/.scratch-keep", b"keep\n")


def _referenced(gp: GitProject) -> None:
    commit_file(gp.project, "docs/ref.md", f"see untracked/scratch/{_SESSION}/subject/a.log\n")
    gp.tree.file(f"{_SESSION}/subject/a.log", b"evidence\n")


def _unpushed(gp: GitProject) -> None:
    commit_file(gp.clone(f"{_SESSION}/subject"), "new.txt", "unpushed\n")


def _depended_on(gp: GitProject) -> None:
    gp.tree.file(f"{_SESSION}/subject/HEAD", b"ref: refs/heads/main\n")
    gp.tree.git_marker(f"{_SIBLING}/wt", gitdir=str(gp.tree.root / _SESSION / "subject"))


def _busy(gp: GitProject) -> None:
    gp.tree.file(f"{_SESSION}/subject/a.log", b"noise\n")


def _noise_elsewhere(gp: GitProject) -> None:
    gp.clone(f"{_SIBLING}/repo")
    gp.tree.file(f"{_SESSION}/other/x.log", b"noise\n")


_SHAPES: dict[str, Callable[[GitProject], None]] = {
    "plain": _plain,
    "kept": _kept,
    "referenced": _referenced,
    "unpushed-repo": _unpushed,
    "depended-on": _depended_on,
    "in-use": _busy,
}


def _scoped_sources(
    gp: GitProject, scope: frozenset[str], cwds: dict[int, Path] | None = None, **extra: Any
) -> ScratchSources:
    return ScratchSources(
        repo=gp.project,
        config=project_config(gp.project),
        budget_seconds=60.0,
        max_inodes=100000,
        scandir=os.scandir,
        wall_clock=time.time,
        budget_clock=time.monotonic,
        process_cwds=lambda: cwds or {1: _CWD},
        git_runner=None,
        classify_young_repos=True,
        retiring=True,
        priority_session=_SESSION,
        scoped_entries=scope,
        **extra,
    )


def _session_rows(gp: GitProject, scope: frozenset[str]) -> dict[str, EntryRow]:
    report, why = judge_scratch_root(_scoped_sources(gp, scope))
    assert report is not None, why
    sub = next(sub for sub in report.sessions if Path(sub.root).name == _SESSION)
    return {row.name: row for row in sub.rows}


class TestAnUnjudgedRowFailsClosed:
    """An entry a scoped run only walked is marked so in data, and nothing can act on it."""

    def test_an_entry_outside_the_scope_is_marked_unjudged(self, gp: GitProject) -> None:
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")
        gp.tree.file(f"{_SESSION}/neighbour.log", b"noise\n")

        rows = _session_rows(gp, frozenset({"done.log"}))

        assert rows["done.log"].judged
        assert not rows["neighbour.log"].judged
        assert rows["neighbour.log"].reasons == (scratch_sweep.UNJUDGED_REASON,)

    def test_an_unjudged_row_is_never_actionable_whatever_its_verdict(
        self, gp: GitProject
    ) -> None:
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")
        gp.tree.file(f"{_SESSION}/neighbour.log", b"noise\n")
        row = _session_rows(gp, frozenset({"done.log"}))["neighbour.log"]

        for verdict in (Verdict.DISPOSABLE, Verdict.UNCERTAIN):
            forged = dataclasses.replace(row, verdict=verdict, ttl_hold=verdict)
            assert pending_verdict(forged) is Verdict.STUCK

    def test_an_empty_scope_judges_nothing(self, gp: GitProject) -> None:
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")
        gp.tree.file(f"{_SESSION}/neighbour.log", b"noise\n")

        rows = _session_rows(gp, frozenset())

        assert rows
        assert not any(row.judged for row in rows.values())

    def test_a_scope_name_that_is_not_a_child_of_the_session_is_not_judged(
        self, gp: GitProject
    ) -> None:
        gp.tree.file(f"{_SIBLING}/other.log", b"noise\n")
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")
        report, why = judge_scratch_root(_scoped_sources(gp, frozenset({_SIBLING})))
        assert report is not None, why

        top = {row.name: row for row in report.rows}

        assert not top[_SIBLING].judged
        assert not any(sub.root.endswith(_SIBLING) for sub in report.sessions)

    def test_a_scoped_run_refuses_a_walk_cursor(self, gp: GitProject) -> None:
        class _Resuming:
            """A walk cursor with a recorded position for every root."""

            def start(self, _root: str) -> str:
                return _SIBLING

        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")
        cursor = _Resuming()

        with pytest.raises(ValueError, match="cursor"):
            judge_scratch_root(_scoped_sources(gp, frozenset({"done.log"}), walk_cursor=cursor))

    def test_retire_never_reads_or_moves_the_walk_cursor(
        self, gp: GitProject, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.core import scratch_walk_cursor

        touched: list[str] = []
        monkeypatch.setattr(
            scratch_walk_cursor.WalkCursor, "start", lambda *_a: touched.append("start")
        )
        monkeypatch.setattr(
            scratch_walk_cursor.WalkCursor, "record", lambda *_a: touched.append("record")
        )
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n", mtime=time.time() - 7200)

        _retire(gp, "done.log", dry_run=False)

        assert touched == []


class TestRetireOutputNamesOnlyTheNamedEntries:
    def test_the_dry_run_has_one_line_per_named_entry_and_no_placeholder(
        self, gp: GitProject
    ) -> None:
        gp.clone(f"{_SIBLING}/repo")
        gp.tree.file(f"{_SESSION}/neighbour.log", b"noise\n")
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n")
        gp.tree.file(f"{_SESSION}/also.log", b"noise\n")

        result = _retire(gp, "done.log", "also.log")

        assert [line.entry for line in result.lines] == ["done.log", "also.log"]
        assert not any(scratch_sweep.UNJUDGED_REASON in line.text for line in result.lines)
        assert not any("neighbour" in line.text or _SIBLING in line.text for line in result.lines)


class TestHoldsTheScopeMustKeep:
    def test_an_alternates_pointer_from_a_sibling_session_refuses_it(self, gp: GitProject) -> None:
        gp.clone(f"{_SESSION}/lender")
        borrower = gp.clone(f"{_SIBLING}/borrower")
        alternates = borrower / ".git" / "objects" / "info" / "alternates"
        alternates.parent.mkdir(parents=True, exist_ok=True)
        alternates.write_text(f"{gp.tree.root / _SESSION / 'lender' / '.git' / 'objects'}\n")

        result = _retire(gp, "lender")

        assert result.refused
        assert "depends on" in _text(result, "lender")

    def test_a_process_inside_the_named_entry_holds_it(self, gp: GitProject) -> None:
        gp.tree.file(f"{_SESSION}/done/a.log", b"noise\n", mtime=time.time() - 7200)
        cwds = {1: gp.tree.root / _SESSION / "done"}

        result = _retire(gp, "done", cwds=cwds)

        assert result.refused
        assert "in use" in _text(result, "done")

    def test_a_process_at_the_session_root_does_not_hold_a_plain_child(
        self, gp: GitProject
    ) -> None:
        """By design, as on the whole-root judgement: retire is the session's own decision.

        The caller's own working directory is usually its session directory, so a process
        there holds no child; one inside the entry does, and in-use is read again at delete.
        """
        gp.tree.file(f"{_SESSION}/done.log", b"noise\n", mtime=time.time() - 7200)
        cwds = {1: gp.tree.root / _SESSION}

        result = _retire(gp, "done.log", cwds=cwds)

        assert _text(result, "done.log") == "would retire done.log (own plain content, 1 path(s))"


class TestTheVerdictEqualsTheWholeRootOne:
    @pytest.mark.parametrize("shape", sorted(_SHAPES))
    @pytest.mark.parametrize("noisy", [False, True])
    def test_the_named_entrys_verdict_is_the_same(
        self, gp: GitProject, shape: str, noisy: bool
    ) -> None:
        _SHAPES[shape](gp)
        if noisy:
            _noise_elsewhere(gp)
        cwds = {1: gp.tree.root / _SESSION / "subject"} if shape == "in-use" else {1: _CWD}
        sources = ScratchSources(
            repo=gp.project,
            config=project_config(gp.project),
            budget_seconds=60.0,
            max_inodes=100000,
            scandir=os.scandir,
            wall_clock=time.time,
            budget_clock=time.monotonic,
            process_cwds=lambda: cwds,
            git_runner=None,
            classify_young_repos=True,
            retiring=True,
            priority_session=_SESSION,
        )
        report, why = judge_scratch_root(sources)
        assert report is not None, why
        sub = next(sub for sub in report.sessions if Path(sub.root).name == _SESSION)
        row: EntryRow = next(row for row in sub.rows if row.name == "subject")

        text = _text(_retire(gp, "subject", cwds=cwds), "subject")

        verdict = pending_verdict(row)
        if verdict is Verdict.DISPOSABLE:
            assert text == "would retire subject"
        elif verdict is Verdict.UNCERTAIN and row.plain_nodes:
            assert text.startswith("would retire subject (own plain") or "changed" in text
        else:
            assert held_description(row) in text
