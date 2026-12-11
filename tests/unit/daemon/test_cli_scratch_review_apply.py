"""``scratch-sweep apply --reviewed ID``: the reviewed clearing route, step 3 (issue #608).

Runs through the real parser, the real sweep on a real git project, the real archive
store and GNU tar. Only the entries a recorded verdict approved are archived, each
restorably; without a verdict, after a withdrawal or a second time, nothing is.
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest
from tests.support.scratch_tree import ScratchTree, build_git_project

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core.scratch_review import (
    DECISION_ARCHIVE,
    DECISION_KEEP,
    REVIEW_LIFETIME_HOURS,
    EntryDecision,
    ReviewStore,
    ReviewVerdict,
)
from claude_code_hooks_daemon.core.scratch_review_markers import prompt_nonce
from claude_code_hooks_daemon.daemon import cli as cli_module
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_scratch_sweep

_DAY = 86400.0
_ELSEWHERE = {1: Path("/elsewhere")}


@pytest.fixture
def tree(tmp_path: Path) -> ScratchTree:
    tree = build_git_project(tmp_path).tree
    (tmp_path / "project" / ".claude" / "hooks-daemon").mkdir(parents=True)
    return tree


def _project(tree: ScratchTree) -> Path:
    return tree.base / "project"


def _store(tree: ScratchTree) -> ReviewStore:
    return ReviewStore(_project(tree) / "untracked" / "scratch-review")


def _cli(tree: ScratchTree, *argv: str, now: float, cwds: dict[int, Path] | None = None) -> int:
    args = build_parser().parse_args(["scratch-sweep", *argv])
    args.project_root = _project(tree)
    seen = cwds if cwds is not None else _ELSEWHERE
    return cmd_scratch_sweep(args, wall_clock=lambda: now, process_cwds=lambda: seen)


def _idle(tree: ScratchTree, name: str, now: float) -> None:
    tree.file(f"{name}/a.txt", b"alpha")
    tree.set_tree_mtime(name, now - 2 * _DAY)


def _request(tree: ScratchTree, capsys: pytest.CaptureFixture[str], *names: str, now: float) -> str:
    assert _cli(tree, "request", *names, "--reason", "abandoned copies", now=now) == 0
    nonce = prompt_nonce(capsys.readouterr().out)
    assert nonce is not None
    return nonce


def _verdict(tree: ScratchTree, request_id: str, **decisions: str) -> None:
    verdict = ReviewVerdict(
        request_id=request_id,
        decisions=tuple(
            EntryDecision(name, decision, "judged") for name, decision in decisions.items()
        ),
        session_id="s",
        agent_id="a",
        models=("claude-opus-5-5",),
        reply_sha256="0" * 64,
        recorded_at=0.0,
    )
    assert _store(tree).create_verdict(verdict)


def _apply(tree: ScratchTree, request_id: str, *, now: float, **kw: dict[int, Path]) -> int:
    return _cli(tree, "apply", "--reviewed", request_id, now=now, cwds=kw.get("cwds"))


@pytest.fixture
def now() -> float:
    # The tree's mtimes stay in the past, so tar restores them without a warning.
    return time.time() + _DAY


class TestOnlyTheApprovedEntriesAreArchived:
    def test_an_approved_entry_goes_and_a_kept_one_stays(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        _idle(tree, "keep-me", now)
        request_id = _request(tree, capsys, "old-copy", "keep-me", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE, "keep-me": DECISION_KEEP})
        assert _apply(tree, request_id, now=now) == 0
        out = capsys.readouterr().out
        assert not (tree.root / "old-copy").exists()
        assert (tree.root / "keep-me" / "a.txt").read_bytes() == b"alpha"
        applied = _store(tree).read_applied(request_id)
        assert applied is not None
        assert set(applied) == {"old-copy"}
        assert applied["old-copy"] in out
        assert "alpha" not in out

    def test_an_entry_not_in_the_request_is_never_touched(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        tree.file("due/a.txt", b"alpha")
        tree.set_tree_mtime("due", now - 10 * _DAY)
        request_id = _request(tree, capsys, "old-copy", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE})
        assert _apply(tree, request_id, now=now) == 0
        assert (tree.root / "due" / "a.txt").exists()

    def test_the_archive_restores(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        request_id = _request(tree, capsys, "old-copy", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE})
        assert _apply(tree, request_id, now=now) == 0
        applied = _store(tree).read_applied(request_id)
        assert applied is not None
        assert _cli(tree, "restore", applied["old-copy"], now=now) == 0
        assert (tree.root / "old-copy" / "a.txt").read_bytes() == b"alpha"


class TestApplyRefuses:
    def _refused(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], request_id: str, now: float
    ) -> str:
        assert _apply(tree, request_id, now=now) == 1
        assert (tree.root / "old-copy" / "a.txt").exists()
        return capsys.readouterr().err

    def test_without_a_recorded_verdict(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        request_id = _request(tree, capsys, "old-copy", now=now)
        assert "no recorded verdict" in self._refused(tree, capsys, request_id, now)

    def test_an_unknown_request(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        assert "no such request" in self._refused(tree, capsys, "f" * 32, now)

    def test_a_malformed_request_id(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        assert "refused" in self._refused(tree, capsys, "../x", now)

    def test_a_withdrawn_verdict(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        request_id = _request(tree, capsys, "old-copy", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE})
        _store(tree).withdraw(request_id)
        assert "withdrawn" in self._refused(tree, capsys, request_id, now)

    def test_a_second_apply(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        _idle(tree, "other", now)
        request_id = _request(tree, capsys, "old-copy", "other", now=now)
        _verdict(tree, request_id, **{"other": DECISION_ARCHIVE, "old-copy": DECISION_KEEP})
        assert _apply(tree, request_id, now=now) == 0
        capsys.readouterr()
        _store(tree).path.joinpath("verdicts", f"{request_id}.json").unlink()
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE})
        assert "already applied" in self._refused(tree, capsys, request_id, now)

    def test_when_the_reviewer_approved_nothing(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        request_id = _request(tree, capsys, "old-copy", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_KEEP})
        assert "approved no entry" in self._refused(tree, capsys, request_id, now)


class TestTheEntryIsJudgedAgainAtApplyTime:
    def test_a_replaced_entry_is_not_archived(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        request_id = _request(tree, capsys, "old-copy", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE})
        shutil.rmtree(tree.root / "old-copy")
        _idle(tree, "old-copy", now)
        assert _apply(tree, request_id, now=now) == 0
        assert (tree.root / "old-copy" / "a.txt").exists()
        assert "not the entry consented to" in capsys.readouterr().out
        assert _store(tree).read_applied(request_id) == {}

    def test_an_entry_in_use_now_is_not_archived(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        request_id = _request(tree, capsys, "old-copy", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE})
        held = {os.getpid(): tree.root.resolve() / "old-copy"}
        assert _apply(tree, request_id, now=now, cwds=held) == 0
        assert (tree.root / "old-copy" / "a.txt").exists()

    def test_a_scratch_keep_marker_added_since_review_is_a_change(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        request_id = _request(tree, capsys, "old-copy", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE})
        tree.file("old-copy/.scratch-keep", b"hold\n")
        tree.set_tree_mtime("old-copy", now - 2 * _DAY)
        assert _apply(tree, request_id, now=now) == 1
        assert "changed since its review" in capsys.readouterr().err
        assert (tree.root / "old-copy" / "a.txt").exists()

    def test_a_scratch_keep_marker_the_change_check_missed_holds_it_at_claim_time(
        self,
        tree: ScratchTree,
        capsys: pytest.CaptureFixture[str],
        now: float,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A marker landing after the change check ran is still read by the apply core.

        The change check is made to see the recorded state unchanged, so only the core's
        fresh classification at claim time stands between the marker and the archive.
        """
        _idle(tree, "old-copy", now)
        request_id = _request(tree, capsys, "old-copy", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE})
        tree.file("old-copy/.scratch-keep", b"hold\n")
        tree.set_tree_mtime("old-copy", now - 2 * _DAY)
        monkeypatch.setattr(cli_module, "_scratch_review_changes", lambda *_args: {})
        assert _apply(tree, request_id, now=now) == 0
        assert (tree.root / "old-copy" / "a.txt").exists()
        assert (tree.root / "old-copy" / ".scratch-keep").exists()
        assert _store(tree).read_applied(request_id) == {}


class TestAStaleOrChangedReviewNeedsAFreshOne:
    def test_a_review_past_its_lifetime_is_refused(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        request_id = _request(tree, capsys, "old-copy", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE})
        later = now + (REVIEW_LIFETIME_HOURS + 1) * Timeout.SECONDS_PER_HOUR
        assert _apply(tree, request_id, now=later) == 1
        assert "fresh review" in capsys.readouterr().err
        assert (tree.root / "old-copy" / "a.txt").exists()
        assert _store(tree).read_applied(request_id) is None

    def test_new_work_written_since_the_review_keeps_the_entry(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        request_id = _request(tree, capsys, "old-copy", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE})
        tree.file("old-copy/b.txt", b"new work", mtime=now - 2 * _DAY)
        assert _apply(tree, request_id, now=now) == 1
        err = capsys.readouterr().err
        assert "changed since its review" in err
        assert "fresh review" in err
        assert (tree.root / "old-copy" / "b.txt").read_bytes() == b"new work"
        assert _store(tree).read_applied(request_id) is None

    def test_a_rewritten_file_of_the_same_size_keeps_the_entry(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        request_id = _request(tree, capsys, "old-copy", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE})
        tree.file("old-copy/a.txt", b"omega", mtime=now - 60)
        assert _apply(tree, request_id, now=now) == 1
        assert "changed since its review" in capsys.readouterr().err
        assert (tree.root / "old-copy" / "a.txt").read_bytes() == b"omega"

    def test_a_changed_entry_is_kept_while_an_unchanged_one_goes(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        _idle(tree, "reused", now)
        request_id = _request(tree, capsys, "old-copy", "reused", now=now)
        _verdict(tree, request_id, **{"old-copy": DECISION_ARCHIVE, "reused": DECISION_ARCHIVE})
        tree.file("reused/b.txt", b"new work", mtime=now - 2 * _DAY)
        assert _apply(tree, request_id, now=now) == 0
        assert "reused" in capsys.readouterr().err
        assert not (tree.root / "old-copy").exists()
        assert (tree.root / "reused" / "b.txt").exists()
        applied = _store(tree).read_applied(request_id)
        assert applied is not None
        assert set(applied) == {"old-copy"}


class TestRequestPrunesExpiredReviews:
    def test_an_expired_request_is_pruned_by_the_next_request(
        self, tree: ScratchTree, capsys: pytest.CaptureFixture[str], now: float
    ) -> None:
        _idle(tree, "old-copy", now)
        _idle(tree, "other", now)
        stale = _request(tree, capsys, "old-copy", now=now)
        _verdict(tree, stale, **{"old-copy": DECISION_ARCHIVE})
        later = now + (REVIEW_LIFETIME_HOURS + 1) * Timeout.SECONDS_PER_HOUR
        fresh = _request(tree, capsys, "other", now=later)
        assert _store(tree).read_request(stale) is None
        assert _store(tree).read_verdict(stale) is None
        assert _store(tree).read_request(fresh) is not None
