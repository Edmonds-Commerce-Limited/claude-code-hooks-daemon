"""Tests for ``branch-keep`` and the keep notes (Plan 00571 Phase 3 slice c)."""

from __future__ import annotations

import calendar
import re
import subprocess
import time
from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import branch_keep
from claude_code_hooks_daemon.core.branch_keep import (
    COMPLETION_ENDED,
    COMPLETION_LIVE,
    COMPLETION_OVERDUE,
    KEEP_NOTES_REF,
    BranchKeepError,
    BranchKeepNotKept,
    BranchKeepSameReason,
    CompletionKeep,
    Keep,
    KeepResult,
    cite_completion,
    completion_default_refs,
    completion_due,
    completion_ended,
    completion_state,
    extend_completion,
    fetch_keeps,
    keep_branch,
    keep_lapsed,
    keep_tracking_ref,
    lift_keep,
    parse_keep_note,
    read_branch_keeps,
    read_keeps,
)
from tests.support import forwarded_socket
from tests.support.git_fixtures import git_setup_timeout


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    bare = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", str(bare)],
        check=True,
        timeout=git_setup_timeout(),
    )
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Tess")
    _git(root, "remote", "add", "origin", str(bare))
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "origin", "main")
    return root


class TestParse:
    def test_reads_the_three_fields(self) -> None:
        body = "Kept-Reason: release branch\nKept-By: Tess\nKept-At: 2026-11-01T10:00:00Z\n"
        keep = parse_keep_note(body, "main")
        assert keep is not None
        assert keep.reason == "release branch"
        assert keep.by == "Tess"
        assert keep.at == 1793527200

    def test_latest_of_several_wins(self) -> None:
        body = (
            "Kept-Reason: old\nKept-By: A\nKept-At: 2026-01-01T00:00:00Z\n\n"
            "Kept-Reason: new\nKept-By: B\nKept-At: 2026-06-01T00:00:00Z\n"
        )
        keep = parse_keep_note(body, "main")
        assert keep is not None and keep.reason == "new"

    def test_garbage_is_none(self) -> None:
        assert parse_keep_note("nothing here", "main") is None


_KEEP_T1 = "Kept-Reason: k\nKept-By: A\nKept-At: 2026-01-01T00:00:00Z\n"
_LIFT_T2 = "Lifted-Reason: l\nLifted-By: B\nLifted-At: 2026-02-01T00:00:00Z\n"
_KEEP_T3 = "Kept-Reason: k2\nKept-By: A\nKept-At: 2026-03-01T00:00:00Z\n"


class TestParseLift:
    def test_newer_lift_means_unkept(self) -> None:
        assert parse_keep_note(_KEEP_T1 + "\n" + _LIFT_T2, "main") is None

    def test_rekeep_after_lift_is_kept(self) -> None:
        keep = parse_keep_note(_KEEP_T1 + "\n" + _LIFT_T2 + "\n" + _KEEP_T3, "main")
        assert keep is not None and keep.reason == "k2"

    def test_order_in_body_does_not_matter_only_timestamp(self) -> None:
        assert parse_keep_note(_LIFT_T2 + "\n" + _KEEP_T1, "main") is None

    def test_older_lift_does_not_cancel_newer_keep(self) -> None:
        keep = parse_keep_note(_LIFT_T2 + "\n" + _KEEP_T3, "main")
        assert keep is not None and keep.reason == "k2"

    def test_equal_timestamps_lift_wins(self) -> None:
        keep = "Kept-Reason: k\nKept-By: A\nKept-At: 2026-02-01T00:00:00Z\n"
        assert parse_keep_note(keep + "\n" + _LIFT_T2, "main") is None
        assert parse_keep_note(_LIFT_T2 + "\n" + keep, "main") is None

    def test_lift_with_bad_stamp_is_ignored(self) -> None:
        bad = "Lifted-Reason: l\nLifted-By: B\nLifted-At: yesterday\n"
        assert parse_keep_note(_KEEP_T1 + "\n" + bad, "main") is not None


_KEEP_A = "Kept-Reason: ka\nKept-Branch: a\nKept-By: A\nKept-At: 2026-01-01T00:00:00Z\n"
_KEEP_B = "Kept-Reason: kb\nKept-Branch: b\nKept-By: B\nKept-At: 2026-01-02T00:00:00Z\n"
_LIFT_A = "Unkept-Reason: la\nUnkept-Branch: a\nUnkept-By: A\nUnkept-At: 2026-02-01T00:00:00Z\n"

#: The reader of a daemon older than issue #487, copied verbatim: a note written now
#: must never read to it as LESS kept than it is, or its sweep deletes a kept branch.
_OLD_FIELD = re.compile(r"^(Kept|Lifted)-(Reason|By|At):[ \t]*(.*)$")


def _old_reader_kept(body: str) -> bool:
    """Whether the pre-#487 ``parse_keep_note`` reads ``body`` as kept (its logic, copied)."""
    entries: list[dict[str, str]] = []
    for line in body.splitlines():
        match = _OLD_FIELD.match(line)
        if match is None:
            continue
        kind, field, value = match.group(1), match.group(2), match.group(3).strip()
        if field == "Reason":
            entries.append({"kind": kind})
        if entries and entries[-1]["kind"] == kind:
            entries[-1][field] = value
    events = [
        (calendar.timegm(time.strptime(e["At"], "%Y-%m-%dT%H:%M:%SZ")), e["kind"] != "Kept")
        for e in entries
        if e.get("Reason") and e.get("At")
    ]
    newest = max(events, default=None)
    return newest is not None and not newest[1]


class TestOldReaderErrsSafe:
    """Review of PR #489: an older daemon must read new notes as kept too much, never too little."""

    def test_a_branch_lift_is_not_a_lift_to_the_old_reader(self) -> None:
        body = _KEEP_A + "\n" + _KEEP_B + "\n" + _LIFT_A
        assert _old_reader_kept(body) is True
        assert parse_keep_note(body, "b") is not None

    def test_a_branch_keep_is_a_whole_tip_keep_to_the_old_reader(self) -> None:
        assert _old_reader_kept(_KEEP_A) is True

    def test_the_written_lift_is_not_a_lift_to_the_old_reader(self, repo: Path) -> None:
        _git(repo, "branch", "a", "main")
        _git(repo, "branch", "b", "main")
        tip = _git(repo, "rev-parse", "main")
        for branch, now in (("a", 1_800_000_000), ("b", 1_800_000_100)):
            keep_branch(repo, [tip], branch=branch, reason="r", remote="origin", user="T", now=now)
        _lift(repo, tip, 1_800_000_200, branch="a")
        body = _git(repo, "notes", f"--ref={KEEP_NOTES_REF}", "show", tip)
        assert _old_reader_kept(body) is True


class TestParsePerBranch:
    """Issue #487: a keep names its branch, and only that branch is kept by it."""

    def test_a_named_keep_keeps_only_its_branch(self) -> None:
        keep = parse_keep_note(_KEEP_A, "a")
        assert keep is not None and keep.reason == "ka"
        assert parse_keep_note(_KEEP_A, "b") is None

    def test_two_named_keeps_at_one_tip_each_stand(self) -> None:
        body = _KEEP_A + "\n" + _KEEP_B
        assert parse_keep_note(body, "a") == Keep("ka", "A", 1767225600)
        assert parse_keep_note(body, "b") == Keep("kb", "B", 1767312000)

    def test_a_named_lift_lifts_only_its_branch(self) -> None:
        body = _KEEP_A + "\n" + _KEEP_B + "\n" + _LIFT_A
        assert parse_keep_note(body, "a") is None
        keep = parse_keep_note(body, "b")
        assert keep is not None and keep.reason == "kb"

    def test_a_legacy_keep_applies_to_every_branch_at_the_tip(self) -> None:
        assert parse_keep_note(_KEEP_T1, "a") is not None
        assert parse_keep_note(_KEEP_T1, "b") is not None

    def test_a_named_lift_over_a_legacy_keep_leaves_the_other_branch_kept(self) -> None:
        body = _KEEP_T1 + "\n" + _LIFT_A
        assert parse_keep_note(body, "a") is None
        assert parse_keep_note(body, "b") is not None

    def test_a_legacy_lift_lifts_every_branch_at_the_tip(self) -> None:
        body = _KEEP_A + "\n" + _KEEP_B + "\n" + _LIFT_T2
        assert parse_keep_note(body, "a") is None
        assert parse_keep_note(body, "b") is None

    def test_an_empty_kept_branch_reads_as_a_legacy_whole_tip_keep(self) -> None:
        body = "Kept-Reason: k\nKept-Branch:\nKept-By: A\nKept-At: 2026-01-01T00:00:00Z\n"
        assert parse_keep_note(body, "a") is not None
        assert parse_keep_note(body, "b") is not None

    def test_an_unkept_entry_without_a_branch_lifts_nothing(self) -> None:
        lift = "Unkept-Reason: l\nUnkept-By: B\nUnkept-At: 2026-02-01T00:00:00Z\n"
        assert parse_keep_note(_KEEP_T1 + "\n" + lift, "a") is not None

    def test_a_branch_named_legacy_lift_lifts_only_that_branch(self) -> None:
        lift = "Lifted-Reason: l\nLifted-Branch: a\nLifted-By: B\nLifted-At: 2026-02-01T00:00:00Z\n"
        body = _KEEP_T1 + "\n" + lift
        assert parse_keep_note(body, "a") is None
        assert parse_keep_note(body, "b") is not None


def _lift(
    repo: Path, tip: str, now: float, reason: str = "gone stale", branch: str = "main"
) -> KeepResult:
    return lift_keep(
        repo, [tip], branch=branch, reason=reason, remote="origin", user="Tess", now=now
    )


class TestPerBranchNotes:
    """Issue #487: two branches at one tip; a keep or lift of one never touches the other."""

    @pytest.fixture
    def tip(self, repo: Path) -> str:
        _git(repo, "branch", "a", "main")
        _git(repo, "branch", "b", "main")
        return _git(repo, "rev-parse", "main")

    def _keep(self, repo: Path, tip: str, branch: str, reason: str, now: float) -> None:
        keep_branch(
            repo, [tip], branch=branch, reason=reason, remote="origin", user="Tess", now=now
        )

    def test_keeping_a_does_not_keep_b(self, repo: Path, tip: str) -> None:
        self._keep(repo, tip, "a", "audit a", 1_800_000_000)
        assert read_keeps(repo, {tip}, "origin", branch="a")[tip].reason == "audit a"
        assert read_keeps(repo, {tip}, "origin", branch="b") == {}
        assert read_keeps(repo, {tip}, "origin", branch="main") == {}

    def test_the_note_names_the_branch(self, repo: Path, tip: str) -> None:
        self._keep(repo, tip, "a", "audit a", 1_800_000_000)
        _lift(repo, tip, 1_800_000_100, branch="a")
        body = _git(repo, "notes", f"--ref={KEEP_NOTES_REF}", "show", tip)
        assert "Kept-Branch: a" in body
        assert "Unkept-Branch: a" in body
        assert "Lifted-" not in body

    def test_keeping_b_after_a_leaves_a_kept(self, repo: Path, tip: str) -> None:
        self._keep(repo, tip, "a", "audit a", 1_800_000_000)
        self._keep(repo, tip, "b", "audit b", 1_800_000_100)
        assert read_keeps(repo, {tip}, "origin", branch="a")[tip].reason == "audit a"
        assert read_keeps(repo, {tip}, "origin", branch="b")[tip].reason == "audit b"

    def test_lifting_a_leaves_the_keep_on_b(self, repo: Path, tip: str) -> None:
        self._keep(repo, tip, "a", "audit a", 1_800_000_000)
        self._keep(repo, tip, "b", "audit b", 1_800_000_100)
        _lift(repo, tip, 1_800_000_200, branch="a")
        assert read_keeps(repo, {tip}, "origin", branch="a") == {}
        assert read_keeps(repo, {tip}, "origin", branch="b")[tip].reason == "audit b"

    def test_lifting_an_unkept_b_beside_a_kept_a_is_not_kept(self, repo: Path, tip: str) -> None:
        self._keep(repo, tip, "a", "audit a", 1_800_000_000)
        with pytest.raises(BranchKeepNotKept):
            _lift(repo, tip, 1_800_000_100, branch="b")

    def test_a_legacy_note_still_keeps_every_branch_at_its_tip(self, repo: Path, tip: str) -> None:
        _git(repo, "notes", f"--ref={KEEP_NOTES_REF}", "add", "-m", _KEEP_T1, tip)
        assert read_keeps(repo, {tip}, "origin", branch="a")[tip].reason == "k"
        assert read_keeps(repo, {tip}, "origin", branch="b")[tip].reason == "k"

    def test_lifting_a_under_a_legacy_keep_leaves_b_kept(self, repo: Path, tip: str) -> None:
        _git(repo, "notes", f"--ref={KEEP_NOTES_REF}", "add", "-m", _KEEP_T1, tip)
        _lift(repo, tip, 1_800_000_000, branch="a")
        assert read_keeps(repo, {tip}, "origin", branch="a") == {}
        assert read_keeps(repo, {tip}, "origin", branch="b")[tip].reason == "k"

    def test_the_keep_follows_the_name_so_a_rename_drops_it(self, repo: Path, tip: str) -> None:
        self._keep(repo, tip, "a", "audit a", 1_800_000_000)
        _git(repo, "branch", "-m", "a", "renamed")
        assert read_keeps(repo, {tip}, "origin", branch="renamed") == {}
        self._keep(repo, tip, "renamed", "audit a", 1_800_000_100)
        assert read_keeps(repo, {tip}, "origin", branch="renamed")[tip].reason == "audit a"

    def test_keeps_of_two_branches_from_two_clones_both_survive_the_union_merge(
        self, repo: Path, tip: str, tmp_path: Path
    ) -> None:
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(other))
        self._keep(repo, tip, "a", "audit a", 1_800_000_000)
        result = keep_branch(
            other, [tip], branch="b", reason="audit b", remote="origin", user="O", now=1_800_000_050
        )
        assert result.pushed is True
        assert fetch_keeps(repo, "origin") is None
        assert read_keeps(repo, {tip}, "origin", branch="a")[tip].reason == "audit a"
        assert read_keeps(repo, {tip}, "origin", branch="b")[tip].reason == "audit b"
        assert read_keeps(other, {tip}, "origin", branch="a")[tip].reason == "audit a"

    def test_read_branch_keeps_resolves_each_branch_on_its_own(self, repo: Path, tip: str) -> None:
        self._keep(repo, tip, "a", "audit a", 1_800_000_000)
        found = read_branch_keeps(repo, {"a": [tip], "b": [tip], "main": [tip]}, "origin")
        assert found == {"a": Keep("audit a", "Tess", 1_800_000_000)}


class TestLift:
    def test_lift_unkeeps_and_pushes(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_000
        )
        result = _lift(repo, tip, 1_800_000_100)
        assert result.pushed is True
        assert read_keeps(repo, {tip}, "origin", branch="main") == {}
        body = _git(repo, "notes", f"--ref={KEEP_NOTES_REF}", "show", tip)
        assert "Kept-Reason: r" in body
        assert "Unkept-Reason: gone stale" in body
        assert "Unkept-By: Tess" in body
        assert "Unkept-At: 2027-01-15T08:01:40Z" in body

    def test_lift_is_visible_from_another_clone(self, repo: Path, tmp_path: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_000
        )
        _lift(repo, tip, 1_800_000_100)
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(other))
        assert fetch_keeps(other, "origin") is None
        assert read_keeps(other, {tip}, "origin", branch="main") == {}

    def test_lift_of_an_unkept_tip_raises_not_kept(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        with pytest.raises(BranchKeepNotKept):
            _lift(repo, tip, 1.0)

    def test_lift_twice_raises_not_kept(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_000
        )
        _lift(repo, tip, 1_800_000_100)
        with pytest.raises(BranchKeepNotKept):
            _lift(repo, tip, 1_800_000_200)

    def test_not_kept_is_a_keep_error(self) -> None:
        assert issubclass(BranchKeepNotKept, BranchKeepError)

    @pytest.mark.parametrize("reason", ["", "  ", "a\nb"])
    def test_bad_reason_refused(self, repo: Path, reason: str) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_000
        )
        with pytest.raises(BranchKeepError):
            _lift(repo, tip, 1_800_000_100, reason=reason)
        assert read_keeps(repo, {tip}, "origin", branch="main")[tip].reason == "r"

    def test_rekeep_after_lift_is_kept_again(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_000
        )
        _lift(repo, tip, 1_800_000_100)
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_200
        )
        assert read_keeps(repo, {tip}, "origin", branch="main")[tip].at == 1_800_000_200

    def test_push_failure_keeps_lift_local_and_gives_retry(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_000
        )
        _git(repo, "remote", "set-url", "origin", str(repo / "missing.git"))
        result = _lift(repo, tip, 1_800_000_100)
        assert result.pushed is False
        assert result.retry_command is not None and KEEP_NOTES_REF in result.retry_command
        assert read_keeps(repo, {tip}, "origin", branch="main") == {}

    def test_rejected_push_is_union_merged_and_retried(self, repo: Path, tmp_path: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_000
        )
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(other))
        fetch_keeps(other, "origin")
        _git(other, "config", "user.email", "o@example.com")
        _git(other, "config", "user.name", "Olly")
        _git(other, "fetch", "-q", "origin", f"+{KEEP_NOTES_REF}:{KEEP_NOTES_REF}")
        assert _git(other, "rev-parse", "main") == tip
        _git(other, "commit", "-q", "--allow-empty", "-m", "second")
        second = _git(other, "rev-parse", "HEAD")
        keep_branch(
            other,
            [second],
            branch="main",
            reason="x",
            remote="origin",
            user="Olly",
            now=1_800_000_050,
        )
        result = _lift(repo, tip, 1_800_000_100)
        assert result.pushed is True
        assert read_keeps(repo, {tip, second}, "origin", branch="main").get(tip) is None
        assert second in read_keeps(repo, {second}, "origin", branch="main")


class TestClockSkew:
    """A new event is stamped after every existing one, so it can never lose to it."""

    def _put(self, repo: Path, ref: str, tip: str, body: str) -> None:
        _git(repo, "notes", f"--ref={ref}", "add", "-f", "-m", body, tip)

    def test_lift_after_a_keep_stamped_later_than_now_still_unkeeps(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="A", now=1_800_000_500
        )
        result = _lift(repo, tip, 1_800_000_095)
        assert result.pushed is True
        assert read_keeps(repo, {tip}, "origin", branch="main") == {}
        body = _git(repo, "notes", f"--ref={KEEP_NOTES_REF}", "show", tip)
        assert "Unkept-At: 2027-01-15T08:08:21Z" in body  # keep time + 1s

    def test_lift_of_a_keep_that_exists_only_in_the_tracking_ref(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        self._put(
            repo,
            keep_tracking_ref("origin"),
            tip,
            "Kept-Reason: k\nKept-By: A\n" "Kept-At: 2027-01-15T08:08:20Z\n",
        )
        assert read_keeps(repo, {tip}, "origin", branch="main")
        result = _lift(repo, tip, 1_800_000_095)
        assert result.pushed is True
        assert read_keeps(repo, {tip}, "origin", branch="main") == {}

    def test_rekeep_after_a_tracking_lift_stamped_later_than_now_is_kept(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        self._put(
            repo,
            keep_tracking_ref("origin"),
            tip,
            _KEEP_T1 + "\nLifted-Reason: l\nLifted-By: B\nLifted-At: 2027-01-15T08:08:20Z\n",
        )
        assert read_keeps(repo, {tip}, "origin", branch="main") == {}
        keep_branch(
            repo,
            [tip],
            branch="main",
            reason="again",
            remote="origin",
            user="Tess",
            now=1_800_000_500,
        )
        assert read_keeps(repo, {tip}, "origin", branch="main")[tip].reason == "again"

    def test_rekeep_in_the_same_second_as_a_tracking_lift_is_kept(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        self._put(repo, keep_tracking_ref("origin"), tip, _KEEP_T1 + "\n" + _LIFT_T2)
        keep_branch(
            repo,
            [tip],
            branch="main",
            reason="again",
            remote="origin",
            user="Tess",
            now=1_769_904_000,
        )
        assert read_keeps(repo, {tip}, "origin", branch="main")[tip].reason == "again"

    def test_an_outcome_that_is_not_the_intended_one_is_an_error(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="A", now=1_800_000_000
        )
        monkeypatch.setattr(
            branch_keep, "_push_with_merge", lambda *a, **k: KeepResult(True, None, None)
        )
        monkeypatch.setattr(
            branch_keep,
            "_write_note",
            lambda *a, **k: None,
        )
        with pytest.raises(BranchKeepError, match="still kept") as raised:
            _lift(repo, tip, 1_800_000_100)
        assert "local note written" in str(raised.value)
        assert "push landed" in str(raised.value)

    def test_a_keep_that_does_not_read_back_is_an_error_naming_what_happened(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tip = _git(repo, "rev-parse", "main")
        monkeypatch.setattr(
            branch_keep, "_push_with_merge", lambda *a, **k: KeepResult(False, "no route", "retry")
        )
        monkeypatch.setattr(branch_keep, "_write_note", lambda *a, **k: None)
        with pytest.raises(BranchKeepError, match="does not read as kept") as raised:
            keep_branch(
                repo, [tip], branch="main", reason="r", remote="origin", user="A", now=1_800_000_000
            )
        assert "local note written" in str(raised.value)
        assert "push failed: no route" in str(raised.value)


class TestReadKeepsAcrossRefs:
    """The newest EVENT across the local and the tracking ref decides."""

    def _put(self, repo: Path, ref: str, tip: str, body: str) -> None:
        _git(repo, "notes", f"--ref={ref}", "add", "-f", "-m", body, tip)

    def test_local_lift_newer_than_tracking_keep_is_unkept(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        self._put(repo, keep_tracking_ref("origin"), tip, _KEEP_T1)
        self._put(repo, KEEP_NOTES_REF, tip, _LIFT_T2)
        assert read_keeps(repo, {tip}, "origin", branch="main") == {}

    def test_tracking_lift_newer_than_local_keep_is_unkept(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        self._put(repo, KEEP_NOTES_REF, tip, _KEEP_T1)
        self._put(repo, keep_tracking_ref("origin"), tip, _LIFT_T2)
        assert read_keeps(repo, {tip}, "origin", branch="main") == {}

    def test_local_rekeep_after_tracking_lift_is_kept(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        self._put(repo, keep_tracking_ref("origin"), tip, _KEEP_T1 + "\n" + _LIFT_T2)
        self._put(repo, KEEP_NOTES_REF, tip, _KEEP_T3)
        assert read_keeps(repo, {tip}, "origin", branch="main")[tip].reason == "k2"

    def test_tracking_rekeep_after_local_lift_is_kept(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        self._put(repo, KEEP_NOTES_REF, tip, _KEEP_T1 + "\n" + _LIFT_T2)
        self._put(repo, keep_tracking_ref("origin"), tip, _KEEP_T3)
        assert read_keeps(repo, {tip}, "origin", branch="main")[tip].reason == "k2"

    def test_older_lift_in_one_ref_does_not_cancel_newer_keep_in_other(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        self._put(repo, KEEP_NOTES_REF, tip, _LIFT_T2)
        self._put(repo, keep_tracking_ref("origin"), tip, _KEEP_T3)
        assert read_keeps(repo, {tip}, "origin", branch="main")[tip].reason == "k2"

    def test_equal_timestamp_lift_wins_across_refs(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        same = "Kept-Reason: k\nKept-By: A\nKept-At: 2026-02-01T00:00:00Z\n"
        self._put(repo, KEEP_NOTES_REF, tip, same)
        self._put(repo, keep_tracking_ref("origin"), tip, _LIFT_T2)
        assert read_keeps(repo, {tip}, "origin", branch="main") == {}


class TestKeep:
    def test_keep_writes_note_and_pushes(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        result = keep_branch(
            repo,
            [tip],
            branch="main",
            reason="needed for audit",
            remote="origin",
            user="Tess",
            now=1_800_000_000,
        )
        assert result.pushed is True
        assert "Kept-Reason: needed for audit" in _git(
            repo, "notes", f"--ref={KEEP_NOTES_REF}", "show", tip
        )
        assert _git(repo, "ls-remote", "origin", KEEP_NOTES_REF)

    def test_read_keeps_returns_only_requested_tips(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_000
        )
        found = read_keeps(repo, {tip, "f" * 40}, "origin", branch="main")
        assert set(found) == {tip}
        assert found[tip] == Keep("r", "Tess", 1_800_000_000)

    def test_read_keeps_without_any_ref_is_empty(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        assert read_keeps(repo, {tip}, "origin", branch="main") == {}

    def test_same_reason_refused(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_000
        )
        with pytest.raises(BranchKeepSameReason):
            keep_branch(
                repo,
                [tip],
                branch="main",
                reason="r",
                remote="origin",
                user="Tess",
                now=1_800_000_100,
            )

    def test_new_reason_replaces(self, repo: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_000
        )
        keep_branch(
            repo, [tip], branch="main", reason="s", remote="origin", user="Tess", now=1_800_000_100
        )
        assert read_keeps(repo, {tip}, "origin", branch="main")[tip].reason == "s"

    @pytest.mark.parametrize("reason", ["", "  ", "a\nb"])
    def test_bad_reason_refused(self, repo: Path, reason: str) -> None:
        with pytest.raises(BranchKeepError):
            keep_branch(
                repo,
                [_git(repo, "rev-parse", "main")],
                branch="main",
                reason=reason,
                remote="origin",
                user="Tess",
                now=1.0,
            )

    def test_push_failure_keeps_local_and_gives_retry(self, repo: Path) -> None:
        _git(repo, "remote", "set-url", "origin", str(repo / "missing.git"))
        tip = _git(repo, "rev-parse", "main")
        result = keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1.0
        )
        assert result.pushed is False
        assert result.retry_command is not None and KEEP_NOTES_REF in result.retry_command
        assert read_keeps(repo, {tip}, "origin", branch="main")[tip].reason == "r"


class TestFetch:
    def test_fetch_into_tracking_ref_is_read(self, repo: Path, tmp_path: Path) -> None:
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_000
        )
        other = tmp_path / "other"
        _git(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(other))
        assert fetch_keeps(other, "origin") is None
        assert _git(other, "rev-parse", "--verify", keep_tracking_ref("origin"))
        assert read_keeps(other, {tip}, "origin", branch="main")[tip].reason == "r"

    def test_fetch_from_remote_without_ref_succeeds(self, repo: Path) -> None:
        assert fetch_keeps(repo, "origin") is None

    def test_fetch_failure_returns_error_text(self, repo: Path) -> None:
        _git(repo, "remote", "set-url", "origin", str(repo / "missing.git"))
        assert fetch_keeps(repo, "origin")


class TestForwardedAgentSocket:
    def test_fetch_carries_the_forwarded_socket(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen = forwarded_socket.spy_remote_env(monkeypatch, branch_keep, "fetch")
        assert fetch_keeps(repo, "origin") is None
        forwarded_socket.assert_forwarded(seen)

    def test_push_carries_the_forwarded_socket(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen = forwarded_socket.spy_remote_env(monkeypatch, branch_keep, "push")
        tip = _git(repo, "rev-parse", "main")
        keep_branch(
            repo, [tip], branch="main", reason="r", remote="origin", user="Tess", now=1_800_000_000
        )
        forwarded_socket.assert_forwarded(seen)


# --- the completion record of a vote-3 `complete` (Plan 00637 Task 4.4, D7) ----------

DAY = 86_400.0
KEPT_AT = 1_800_000_000.0


def _completion(repo: Path, *, tip: str | None = None) -> CompletionKeep:
    recorded = _git(repo, "rev-parse", "refs/heads/feat").strip()
    tip = tip or recorded
    return CompletionKeep(
        verdict_id="d" * 32,
        branch="feat",
        tip=tip,
        commits=(recorded,),
        remote="",
        recorded_at=KEPT_AT,
    )


@pytest.fixture
def feat(repo: Path) -> Path:
    """``feat`` holds one commit ``main`` does not."""
    _git(repo, "switch", "-q", "-c", "feat")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "feature work")
    _git(repo, "switch", "-q", "main")
    return repo


def _state(
    repo: Path, keep: CompletionKeep, now: float, days: int = 7, *, ref: str | None = None
) -> str:
    return completion_state(
        repo,
        keep,
        default_refs=completion_default_refs("main", "origin"),
        now=now,
        max_age_days=days,
        ref=ref,
    )


class TestCompletionDate:
    def test_due_is_the_keep_age_from_the_record(self, feat: Path) -> None:
        assert completion_due(_completion(feat), max_age_days=7) == KEPT_AT + 7 * DAY

    def test_live_before_the_date_and_overdue_from_it(self, feat: Path) -> None:
        keep = _completion(feat)
        assert _state(feat, keep, KEPT_AT + 7 * DAY - 1) == COMPLETION_LIVE
        assert _state(feat, keep, KEPT_AT + 7 * DAY) == COMPLETION_OVERDUE

    def test_one_extension_moves_the_date_from_the_extension(self, feat: Path) -> None:
        extended = extend_completion(
            _completion(feat),
            reason="review found a missing case",
            now=KEPT_AT + DAY,
            max_age_days=7,
        )
        assert completion_due(extended, max_age_days=7) == KEPT_AT + 8 * DAY
        with pytest.raises(BranchKeepError, match="once"):
            extend_completion(extended, reason="again", now=KEPT_AT + 2 * DAY, max_age_days=7)

    def test_an_overdue_record_cannot_be_extended(self, feat: Path) -> None:
        with pytest.raises(BranchKeepError, match="overdue"):
            extend_completion(
                _completion(feat), reason="late", now=KEPT_AT + 7 * DAY, max_age_days=7
            )

    def test_an_extension_needs_a_reason(self, feat: Path) -> None:
        with pytest.raises(BranchKeepError, match="reason"):
            extend_completion(_completion(feat), reason=" ", now=KEPT_AT, max_age_days=7)

    @pytest.mark.parametrize("moved", [False, True])
    def test_it_lapses_after_the_extension_moved_or_not(self, feat: Path, moved: bool) -> None:
        keep = extend_completion(
            _completion(feat), reason="one more pass", now=KEPT_AT + 6 * DAY, max_age_days=7
        )
        if moved:
            _git(feat, "switch", "-q", "feat")
            _git(feat, "commit", "-q", "--allow-empty", "-m", "an empty commit earns nothing")
            _git(feat, "switch", "-q", "main")
        due = KEPT_AT + 13 * DAY
        assert _state(feat, keep, due - 1) == COMPLETION_LIVE
        assert _state(feat, keep, due) == COMPLETION_OVERDUE

    def test_the_record_ends_on_merge(self, feat: Path) -> None:
        _git(feat, "merge", "-q", "--no-edit", "feat")
        assert _state(feat, _completion(feat), KEPT_AT + 30 * DAY) == COMPLETION_ENDED

    def test_the_record_ends_with_the_branch(self, feat: Path) -> None:
        keep = _completion(feat)
        _git(feat, "branch", "-q", "-D", "feat")
        assert _state(feat, keep, KEPT_AT) == COMPLETION_ENDED


def _reuse_name(repo: Path, *, merged: bool) -> None:
    """End feat (merged, or deleted unmerged), then create a new feat holding new work."""
    if merged:
        _git(repo, "merge", "-q", "--no-ff", "--no-edit", "feat")
    _git(repo, "branch", "-q", "-D", "feat")
    _git(repo, "switch", "-q", "-c", "feat")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "different work under the old name")
    _git(repo, "switch", "-q", "main")


class TestCompletionIsBoundToTheWork:
    """A record is the WORK it was written for, never the name: a reused name is new work."""

    @pytest.mark.parametrize("merged", [True, False])
    def test_a_reused_name_does_not_inherit_the_record(self, feat: Path, merged: bool) -> None:
        keep = _completion(feat)
        _reuse_name(feat, merged=merged)
        assert _state(feat, keep, KEPT_AT) == COMPLETION_ENDED
        assert _state(feat, keep, KEPT_AT + 30 * DAY) == COMPLETION_ENDED

    def test_a_branch_moved_past_the_kept_work_still_carries_it(self, feat: Path) -> None:
        keep = _completion(feat)
        _git(feat, "switch", "-q", "feat")
        _git(feat, "commit", "-q", "--allow-empty", "-m", "more")
        _git(feat, "switch", "-q", "main")
        assert _state(feat, keep, KEPT_AT) == COMPLETION_LIVE

    def test_work_merged_on_the_remote_default_ends_it(self, feat: Path) -> None:
        keep = _completion(feat)
        # The local main is stale; the remote-tracking default already holds the work.
        _git(feat, "update-ref", "refs/remotes/origin/main", keep.tip)
        assert _state(feat, keep, KEPT_AT + 30 * DAY) == COMPLETION_ENDED

    def test_a_kept_commit_this_repository_lacks_ends_it(self, feat: Path) -> None:
        keep = _completion(feat, tip="f" * 40)
        assert _state(feat, keep, KEPT_AT) == COMPLETION_ENDED

    def test_a_remote_only_record_reads_its_remote_copy(self, feat: Path) -> None:
        keep = replace(_completion(feat), remote="origin")
        assert _state(feat, keep, KEPT_AT) == COMPLETION_ENDED
        _git(feat, "update-ref", "refs/remotes/origin/feat", keep.tip)
        assert _state(feat, keep, KEPT_AT) == COMPLETION_LIVE
        # Judged against the local branch that carries the same work, it holds it too.
        _git(feat, "update-ref", "-d", "refs/remotes/origin/feat")
        assert _state(feat, keep, KEPT_AT, ref="refs/heads/feat") == COMPLETION_LIVE

    def test_completion_ended_is_the_date_free_part_of_the_state(self, feat: Path) -> None:
        keep = _completion(feat)
        refs = completion_default_refs("main", "origin")
        assert completion_ended(feat, keep, default_refs=refs) is False
        _git(feat, "branch", "-q", "-D", "feat")
        assert completion_ended(feat, keep, default_refs=refs) is True


class TestCompletionCitation:
    @pytest.mark.parametrize("citation", ["Plan 00637 Task 4.4", "plan 00637", "#512", "issue #9"])
    def test_a_plan_task_or_issue_is_accepted(self, feat: Path, citation: str) -> None:
        assert cite_completion(_completion(feat), citation).citation == citation

    @pytest.mark.parametrize("citation", ["", "later", "Plan 637", "#", "#12; rm -rf"])
    def test_anything_else_is_refused(self, feat: Path, citation: str) -> None:
        with pytest.raises(BranchKeepError, match="plan task or"):
            cite_completion(_completion(feat), citation)

    def test_the_record_round_trips(self, feat: Path) -> None:
        keep = extend_completion(
            cite_completion(_completion(feat), "#512"), reason="r", now=KEPT_AT, max_age_days=7
        )
        assert CompletionKeep.from_dict(keep.to_dict()) == keep


class TestKeepLapsed:
    """N862: the one lapse rule shared by the inventory and the stop guard."""

    def test_a_keep_lapses_at_its_max_age(self) -> None:
        assert keep_lapsed(0.0, now=86_400.0, max_age_days=1.0) is True
        assert keep_lapsed(0.0, now=86_399.0, max_age_days=1.0) is False

    def test_a_keep_stamped_slightly_in_the_future_counts_as_made_now(self) -> None:
        assert keep_lapsed(3_600.0, now=0.0, max_age_days=1.0) is False
