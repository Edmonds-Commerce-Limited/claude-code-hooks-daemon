"""Tests for reland_detection: a topic re-landed under new commit ids (Plan 00655 Task 2.7).

Owner rule (issue #629): work lands on the default branch only by merging its
original commits. A cherry-pick or a rebased copy that lands instead carries the
same change under a new id, so the original branch never reads as merged. The
reading compares the patch-id of every commit a push adds to the default branch
with the commits other branch refs hold that the pushed tip does not.

Every test builds a real repository with a bare "remote" under ``tmp_path``.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils.default_branch_landing import LandingPolicy
from claude_code_hooks_daemon.utils.reland_detection import (
    RelandReading,
    describe_relandings,
    reland_advisory,
    relanded_commits,
    relanded_commits_pushed,
)
from tests.support.git_fixtures import run_git

_REMOTE = "origin"
_DEFAULT = "main"
_PLAN_DIR = "CLAUDE/Plan"
_GENERATED = "Auto: hooks daemon regenerated CLAUDE.md handler guidance"
_POLICY = LandingPolicy(plan_dir=_PLAN_DIR, generated_claude_md_subject=_GENERATED)


def _default_for(_repo: Path) -> str | None:
    return _DEFAULT


def _sha(repo: Path, rev: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", rev],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _commit_file(repo: Path, rel_path: str, text: str) -> str:
    path = repo / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{text}\n", encoding="utf-8")
    run_git(repo, "add", rel_path)
    run_git(repo, "commit", "-m", text)
    return _sha(repo, "HEAD")


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone on ``main`` in sync with a bare ``origin`` holding one root commit."""
    seed = tmp_path / "seed"
    seed.mkdir()
    run_git(seed, "init", "-b", _DEFAULT)
    for key, value in (("user.email", "t@t"), ("user.name", "tester")):
        run_git(seed, "config", key, value)
    run_git(seed, "config", "commit.gpgsign", "false")
    _commit_file(seed, "README.md", "root")
    bare = tmp_path / "remote.git"
    run_git(tmp_path, "clone", "--bare", str(seed), str(bare))
    work = tmp_path / "work"
    run_git(tmp_path, "clone", str(bare), str(work))
    for key, value in (("user.email", "t@t"), ("user.name", "tester")):
        run_git(work, "config", key, value)
    run_git(work, "config", "commit.gpgsign", "false")
    return work


def _topic(repo: Path, name: str = "topic", path: str = "src/feature.py") -> str:
    """A topic one commit ahead of main; main checked out again. Returns its commit."""
    run_git(repo, "checkout", "-b", name, _DEFAULT)
    sha = _commit_file(repo, path, f"{name} work")
    run_git(repo, "checkout", _DEFAULT)
    return sha


def _commit_dated(repo: Path, rel_path: str, text: str, date: str) -> str:
    """Commit ``text`` to ``rel_path`` with author date ``date`` (an ISO 8601 stamp)."""
    path = repo / rel_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{text}\n", encoding="utf-8")
    run_git(repo, "add", rel_path)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", f"{text} at {date}"],
        check=True,
        capture_output=True,
        env={**os.environ, "GIT_AUTHOR_DATE": date},
    )
    return _sha(repo, "HEAD")


def _committed_after(repo: Path, earlier: str, *git_args: str, seconds: int = 3600) -> str:
    """Run ``git <git_args>`` with a committer date ``seconds`` after ``earlier``'s; return HEAD."""
    stamp = int(
        subprocess.run(
            ["git", "-C", str(repo), "log", "-1", "--format=%ct", earlier],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    )
    subprocess.run(
        ["git", "-C", str(repo), *git_args],
        check=True,
        capture_output=True,
        env={**os.environ, "GIT_COMMITTER_DATE": f"@{stamp + seconds} +0000"},
    )
    return _sha(repo, "HEAD")


def _other_clone(repo: Path, branch: str) -> Path:
    """A second clone of the origin on ``branch``, as another machine would push from."""
    other = repo.parent / "other"
    run_git(repo.parent, "clone", "-b", branch, str(repo.parent / "remote.git"), str(other))
    for key, value in (("user.email", "t@t"), ("user.name", "tester")):
        run_git(other, "config", key, value)
    run_git(other, "config", "commit.gpgsign", "false")
    return other


def _merge(repo: Path, branch: str) -> None:
    run_git(repo, "merge", "--no-ff", "-m", f"Merge {branch}", branch)


def _reading(repo: Path, cap: int = 1000) -> RelandReading:
    base = _sha(repo, f"{_REMOTE}/{_DEFAULT}")
    return relanded_commits(repo, _sha(repo, _DEFAULT), base, _DEFAULT, _POLICY, cap=cap)


class TestRelandedCommits:
    def test_cherry_pick_onto_a_merge_branch_then_merged_is_found(self, clone: Path) -> None:
        original = _topic(clone)
        run_git(clone, "checkout", "-b", "main-merge-branch", _DEFAULT)
        run_git(clone, "cherry-pick", "-x", "topic")
        copy = _sha(clone, "HEAD")
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "main-merge-branch")
        reading = _reading(clone)
        assert [(r.sha, r.original, r.ref) for r in reading.relandings] == [
            (copy, original, "topic")
        ]

    def test_cherry_pick_straight_onto_main_is_found(self, clone: Path) -> None:
        original = _topic(clone)
        run_git(clone, "cherry-pick", "-x", "topic")
        reading = _reading(clone)
        assert [r.original for r in reading.relandings] == [original]

    def test_a_no_ff_merge_of_the_topic_is_not_found(self, clone: Path) -> None:
        _topic(clone)
        _merge(clone, "topic")
        assert _reading(clone).relandings == ()

    def test_a_revert_of_a_merged_topic_is_not_found(self, clone: Path) -> None:
        _topic(clone)
        _merge(clone, "topic")
        run_git(clone, "push", _REMOTE, _DEFAULT)
        run_git(clone, "fetch", _REMOTE)
        run_git(clone, "checkout", "-b", "undo", _DEFAULT)
        run_git(clone, "revert", "--no-edit", "topic")
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "undo")
        assert _reading(clone).relandings == ()

    def test_rebased_copy_merged_while_the_original_ref_exists_is_found(self, clone: Path) -> None:
        original = _topic(clone)
        run_git(clone, "push", _REMOTE, "topic")
        _commit_file(clone, "CLAUDE/Plan/00001-x/PLAN.md", "main moved on")
        run_git(clone, "checkout", "-b", "topic-v2", "topic")
        run_git(clone, "rebase", _DEFAULT)
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "topic-v2")
        found = _reading(clone).relandings
        assert [r.original for r in found] == [original]
        assert found[0].ref in {"topic", "origin/topic"}

    def test_own_topic_rebased_and_merged_with_a_stale_remote_copy_is_not_found(
        self, clone: Path
    ) -> None:
        """origin/topic holds the pre-rebase commit, but topic itself is what lands."""
        _topic(clone)
        run_git(clone, "push", _REMOTE, "topic")
        _commit_file(clone, "src/other.py", "main moved on")
        run_git(clone, "push", _REMOTE, _DEFAULT)
        run_git(clone, "checkout", "topic")
        run_git(clone, "rebase", _DEFAULT)
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "topic")
        assert _reading(clone).relandings == ()

    def test_stale_remote_copy_of_a_differently_named_branch_is_still_found(
        self, clone: Path
    ) -> None:
        """Only the SAME-named local branch landing excuses its remote-tracking copy."""
        original = _topic(clone)
        run_git(clone, "push", _REMOTE, "topic")
        run_git(clone, "branch", "-D", "topic")
        _commit_file(clone, "src/other.py", "main moved on")
        run_git(clone, "push", _REMOTE, _DEFAULT)
        run_git(clone, "checkout", "-b", "topic-v2", f"{_REMOTE}/topic")
        run_git(clone, "rebase", _DEFAULT)
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "topic-v2")
        found = _reading(clone).relandings
        assert [(r.original, r.ref) for r in found] == [(original, "origin/topic")]

    def test_stacked_branch_holding_the_pre_rebase_base_is_stale_not_relanded(
        self, clone: Path
    ) -> None:
        """Review finding S2: B was stacked on A; A was rebased and merged; B is untouched."""
        original = _topic(clone, "a", "src/a.py")
        run_git(clone, "checkout", "-b", "b", "a")
        _commit_file(clone, "src/b.py", "b work")
        run_git(clone, "checkout", _DEFAULT)
        _commit_file(clone, "src/other.py", "main moved on")
        run_git(clone, "push", _REMOTE, _DEFAULT)
        run_git(clone, "checkout", "a")
        run_git(clone, "rebase", _DEFAULT)
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "a")
        reading = _reading(clone)
        assert reading.relandings == ()
        assert [(r.original, r.ref) for r in reading.stale] == [(original, "b")]

    def test_branch_whose_copied_commit_sits_above_its_own_work_is_still_found(
        self, clone: Path
    ) -> None:
        """A commit picked off the top of a branch is a cherry-pick, not a stale base."""
        run_git(clone, "checkout", "-b", "topic", _DEFAULT)
        _commit_file(clone, "src/first.py", "first")
        original = _commit_file(clone, "src/second.py", "second")
        run_git(clone, "checkout", _DEFAULT)
        run_git(clone, "cherry-pick", "-x", original)
        reading = _reading(clone)
        assert [r.original for r in reading.relandings] == [original]
        assert reading.stale == ()

    def test_round_two_pushed_from_another_clone_and_cherry_picked_is_found(
        self, clone: Path
    ) -> None:
        """Re-review S1-FN: local topic landed round one; origin/topic moved on since.

        The local topic being merged does not excuse origin/topic: the copy that
        lands is on another branch, and local topic does not carry it.
        """
        _topic(clone)
        run_git(clone, "push", _REMOTE, "topic")
        _merge(clone, "topic")
        run_git(clone, "push", _REMOTE, _DEFAULT)
        other = _other_clone(clone, "topic")
        round_two = _commit_file(other, "src/round2.py", "round two")
        run_git(other, "push", _REMOTE, "topic")
        run_git(clone, "fetch", _REMOTE)
        run_git(clone, "checkout", "-b", "t2", _DEFAULT)
        run_git(clone, "cherry-pick", "-x", f"{_REMOTE}/topic")
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "t2")
        found = _reading(clone).relandings
        assert [(r.original, r.ref) for r in found] == [(round_two, "origin/topic")]

    def test_empty_local_branch_of_the_same_name_does_not_excuse_its_remote(
        self, clone: Path
    ) -> None:
        """Re-review S1-FN2: local topic sits at main; origin/topic is another clone's work."""
        run_git(clone, "branch", "topic", _DEFAULT)
        other = _other_clone(clone, _DEFAULT)
        run_git(other, "checkout", "-b", "topic")
        theirs = _commit_file(other, "src/theirs.py", "their work")
        run_git(other, "push", _REMOTE, "topic")
        run_git(clone, "fetch", _REMOTE)
        run_git(clone, "checkout", "-b", "t2", _DEFAULT)
        run_git(clone, "cherry-pick", "-x", f"{_REMOTE}/topic")
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "t2")
        found = _reading(clone).relandings
        assert [(r.original, r.ref) for r in found] == [(theirs, "origin/topic")]

    def test_oldest_commit_of_a_longer_branch_cherry_picked_forward_is_found(
        self, clone: Path
    ) -> None:
        """Re-review S4b: fix1 under fix2 on maint, fix1 picked onto fwd and merged.

        The shape looks stacked, but no landed branch ever held fix1 itself
        (no origin copy, no reflog entry), so it is a cherry-pick, not a rebase.
        """
        run_git(clone, "checkout", "-b", "maint", _DEFAULT)
        fix1 = _commit_file(clone, "src/fix1.py", "fix one")
        _commit_file(clone, "src/fix2.py", "fix two")
        run_git(clone, "checkout", "-b", "fwd", _DEFAULT)
        run_git(clone, "cherry-pick", "-x", fix1)
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "fwd")
        reading = _reading(clone)
        assert [(r.original, r.ref) for r in reading.relandings] == [(fix1, "maint")]
        assert reading.stale == ()

    def test_stacked_branch_whose_base_landed_from_a_pushed_copy_is_stale(
        self, clone: Path
    ) -> None:
        """The landed branch's remote-tracking copy holding the originals also counts."""
        original = _topic(clone, "a", "src/a.py")
        run_git(clone, "push", _REMOTE, "a")
        run_git(clone, "checkout", "-b", "b", "a")
        _commit_file(clone, "src/b.py", "b work")
        run_git(clone, "checkout", _DEFAULT)
        _commit_file(clone, "src/other.py", "main moved on")
        run_git(clone, "push", _REMOTE, _DEFAULT)
        run_git(clone, "checkout", "-b", "a2", "a")
        run_git(clone, "branch", "-D", "a")
        run_git(clone, "rebase", _DEFAULT)
        run_git(clone, "branch", "-m", "a")
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "a")
        reading = _reading(clone)
        assert reading.relandings == ()
        assert (original, "b") in [(r.original, r.ref) for r in reading.stale]

    def test_remote_tracking_ref_alone_holds_the_original(self, clone: Path) -> None:
        original = _topic(clone)
        run_git(clone, "push", _REMOTE, "topic")
        run_git(clone, "branch", "-D", "topic")
        run_git(clone, "cherry-pick", "-x", original)
        found = _reading(clone).relandings
        assert [(r.original, r.ref) for r in found] == [(original, "origin/topic")]

    def test_plan_only_copy_is_exempt(self, clone: Path) -> None:
        _topic(clone, path="CLAUDE/Plan/00002-y/PLAN.md")
        run_git(clone, "cherry-pick", "-x", "topic")
        assert _reading(clone).relandings == ()

    def test_same_paths_but_different_change_is_not_found(self, clone: Path) -> None:
        _topic(clone)
        _commit_file(clone, "src/feature.py", "a different change")
        assert _reading(clone).relandings == ()

    def test_same_change_made_independently_on_two_branches_is_not_found(self, clone: Path) -> None:
        """Equal patches written separately carry different author dates: not a copy."""
        for name, date in (
            ("fix-x", "2026-01-01T10:00:00+0000"),
            ("fix-y", "2026-01-02T10:00:00+0000"),
        ):
            run_git(clone, "checkout", "-b", name, _DEFAULT)
            _commit_dated(clone, "src/shared.py", "the same fix", date)
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "fix-x")
        assert _reading(clone).relandings == ()

    def test_same_change_by_another_author_is_not_found(self, clone: Path) -> None:
        _topic(clone, "fix-x", "src/shared.py")
        run_git(clone, "checkout", "-b", "fix-y", _DEFAULT)
        (clone / "src").mkdir(exist_ok=True)
        (clone / "src/shared.py").write_text("fix-x work\n", encoding="utf-8")
        run_git(clone, "add", "src/shared.py")
        run_git(clone, "-c", "user.name=someone else", "commit", "-m", "fix-x work")
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "fix-y")
        assert _reading(clone).relandings == ()

    def test_cherry_pick_keeps_the_author_so_is_still_found(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "topic", _DEFAULT)
        original = _commit_dated(clone, "src/feature.py", "dated", "2026-01-01T10:00:00+0000")
        run_git(clone, "checkout", _DEFAULT)
        run_git(clone, "cherry-pick", "-x", "topic")
        assert [r.original for r in _reading(clone).relandings] == [original]

    def test_landing_the_originals_is_not_refused_by_a_later_copy_elsewhere(
        self, clone: Path
    ) -> None:
        """Issue #793: the originals land; a probe branch holds a LATER cherry-picked copy.

        Patch-id and author match both ways round. The probe's commit was made
        after the original and its ``-x`` trailer names the pushed commit, so it is
        recognised as the copy and nothing is re-landed.
        """
        original = _topic(clone, "feature")
        run_git(clone, "checkout", "-b", "probe", _DEFAULT)
        _commit_file(clone, "docs/probe-base.md", "probe base")
        _committed_after(clone, original, "cherry-pick", "-x", "feature")
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "feature")
        assert _reading(clone).relandings == ()

    def test_the_trailer_is_read_in_the_one_batched_authorship_call(
        self, clone: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Issue #793: reading a copy's trailer costs no git call of its own per candidate."""
        from claude_code_hooks_daemon.utils import git_repo, reland_detection

        original = _topic(clone, "feature")
        run_git(clone, "checkout", "-b", "probe", _DEFAULT)
        _commit_file(clone, "docs/probe-base.md", "probe base")
        _committed_after(clone, original, "cherry-pick", "-x", "feature")
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "feature")
        calls: list[tuple[str, ...]] = []

        def counting(
            cwd: Path, *args: str, stdin_text: str | None = None
        ) -> subprocess.CompletedProcess[str]:
            calls.append(args)
            return git_repo.run_git(cwd, *args, stdin_text=stdin_text)

        monkeypatch.setattr(reland_detection, "run_git", counting)
        assert _reading(clone).relandings == ()
        assert [a for a in calls if a[:2] == ("log", "-1")] == []
        assert len([a for a in calls if "--no-walk=unsorted" in a]) == 1

    def test_a_later_copy_without_a_trailer_is_refused_as_a_copy_to_retire(
        self, clone: Path
    ) -> None:
        """Issue #793 without ``-x``: no evidence names the probe as the copy.

        Commit order alone cannot tell a later copy from an original rebased after
        its copy was made, so the push is still refused; but the refusal names the
        newer probe commit as possibly a copy to retire, never as a branch to merge.
        """
        original = _topic(clone, "feature")
        run_git(clone, "checkout", "-b", "probe", _DEFAULT)
        _commit_file(clone, "docs/probe-base.md", "probe base")
        _committed_after(clone, original, "cherry-pick", "feature")
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "feature")
        reading = _reading(clone)
        assert [(r.sha, r.ref, r.held_is_newer) for r in reading.relandings] == [
            (original, "probe", True)
        ]
        text = describe_relandings(reading)
        assert "was committed later" in text
        assert f"retire probe only if {_sha(clone, 'probe')[:12]} was cherry-picked FROM" in text

    def test_a_later_trailer_naming_another_commit_excuses_nothing(self, clone: Path) -> None:
        """Only a trailer naming the PUSHED commit marks the held one as its copy."""
        original = _topic(clone, "feature")
        run_git(clone, "checkout", "-b", "probe", _DEFAULT)
        _commit_file(clone, "docs/probe-base.md", "probe base")
        _committed_after(clone, original, "cherry-pick", "feature")
        other_source = "(cherry picked from commit " + "0" * 40 + ")"
        _committed_after(
            clone, original, "commit", "--amend", "-m", f"feature work\n\n{other_source}"
        )
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "feature")
        assert [(r.sha, r.ref) for r in _reading(clone).relandings] == [(original, "probe")]

    def test_an_original_rewritten_after_its_copy_still_refuses_the_copy(self, clone: Path) -> None:
        """Commit order alone is not proof: the topic is rebased AFTER a copy of it was made.

        The rewritten original is now the newer commit, but nothing marks it as a
        copy of the pushed one, so the copy landing is still a re-landing.
        """
        first = _topic(clone, "topic")
        run_git(clone, "checkout", "-b", "main-merge-branch", _DEFAULT)
        copy = _committed_after(clone, first, "cherry-pick", "topic")
        run_git(clone, "checkout", _DEFAULT)
        _commit_file(clone, "docs/moved-on.md", "main moved on")
        run_git(clone, "checkout", "topic")
        rewritten = _committed_after(clone, copy, "rebase", "--force-rebase", _DEFAULT)
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "main-merge-branch")
        reading = _reading(clone)
        assert [(r.sha, r.original, r.held_is_newer) for r in reading.relandings] == [
            (copy, rewritten, True)
        ]
        assert "rebased or rebuilt topic, merge topic instead" in describe_relandings(reading)

    def test_a_copy_made_in_the_same_second_is_still_refused(self, clone: Path) -> None:
        original = _topic(clone, "topic")
        run_git(clone, "checkout", "-b", "main-merge-branch", _DEFAULT)
        copy = _committed_after(clone, original, "cherry-pick", "-x", "topic", seconds=0)
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "main-merge-branch")
        assert [(r.sha, r.original) for r in _reading(clone).relandings] == [(copy, original)]

    def test_a_later_copy_does_not_excuse_an_original_held_elsewhere(self, clone: Path) -> None:
        """Two held commits share the patch: a later probe copy AND the true original.

        The probe copy names the pushed commit, but the true original is older
        and on its own branch, so the pushed commit is still a re-landing of it.
        """
        original = _topic(clone, "topic")
        run_git(clone, "checkout", "-b", "main-merge-branch", _DEFAULT)
        copy = _committed_after(clone, original, "cherry-pick", "topic")
        run_git(clone, "checkout", "-b", "probe", _DEFAULT)
        _commit_file(clone, "docs/probe-base.md", "probe base")
        _committed_after(clone, copy, "cherry-pick", "-x", "main-merge-branch")
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "main-merge-branch")
        assert [(r.sha, r.original) for r in _reading(clone).relandings] == [(copy, original)]

    def test_landing_a_later_copy_is_still_refused(self, clone: Path) -> None:
        """Regression pin for #793's other direction: a later copy landing is a re-landing.

        It passes with or without the fix; it guards the fix from going too far.
        """
        original = _topic(clone, "feature")
        run_git(clone, "checkout", "-b", "main-merge-branch", _DEFAULT)
        copy = _committed_after(clone, original, "cherry-pick", "-x", "feature")
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "main-merge-branch")
        assert [(r.sha, r.original) for r in _reading(clone).relandings] == [(copy, original)]

    def test_empty_commits_are_not_matched(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "topic", _DEFAULT)
        run_git(clone, "commit", "--allow-empty", "-m", "empty one")
        run_git(clone, "checkout", _DEFAULT)
        run_git(clone, "commit", "--allow-empty", "-m", "empty two")
        assert _reading(clone).relandings == ()

    def test_unknown_base_reads_nothing(self, clone: Path) -> None:
        _topic(clone)
        run_git(clone, "cherry-pick", "-x", "topic")
        reading = relanded_commits(clone, _sha(clone, _DEFAULT), None, _DEFAULT, _POLICY)
        assert reading == RelandReading(relandings=(), window_capped=False)

    def test_window_cap_is_reported(self, clone: Path) -> None:
        _topic(clone, "one", "src/one.py")
        _topic(clone, "two", "src/two.py")
        _commit_file(clone, "src/three.py", "three")
        reading = _reading(clone, cap=1)
        assert reading.window_capped is True
        assert reading.relandings == ()

    def test_window_not_capped_when_under_the_limit(self, clone: Path) -> None:
        _topic(clone)
        _commit_file(clone, "src/three.py", "three")
        assert _reading(clone).window_capped is False


class TestRelandedCommitsPushed:
    def test_push_of_main_carrying_a_copy_is_found(self, clone: Path) -> None:
        original = _topic(clone)
        run_git(clone, "checkout", "-b", "main-merge-branch", _DEFAULT)
        run_git(clone, "cherry-pick", "-x", "topic")
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "main-merge-branch")
        reading = relanded_commits_pushed(
            "git push origin main", clone, _default_for, _REMOTE, _POLICY
        )
        assert [r.original for r in reading.relandings] == [original]

    def test_push_of_a_topic_branch_is_not_read(self, clone: Path) -> None:
        _topic(clone)
        run_git(clone, "checkout", "-b", "copy", _DEFAULT)
        run_git(clone, "cherry-pick", "-x", "topic")
        reading = relanded_commits_pushed(
            "git push origin copy", clone, _default_for, _REMOTE, _POLICY
        )
        assert reading.relandings == ()

    def test_a_command_with_no_push_is_not_read(self, clone: Path) -> None:
        _topic(clone)
        run_git(clone, "cherry-pick", "-x", "topic")
        reading = relanded_commits_pushed("git status", clone, _default_for, _REMOTE, _POLICY)
        assert reading.relandings == ()


class TestRelandAdvisory:
    def test_names_the_stacked_branch_and_says_rebase(self, clone: Path) -> None:
        _topic(clone, "a", "src/a.py")
        run_git(clone, "checkout", "-b", "b", "a")
        _commit_file(clone, "src/b.py", "b work")
        run_git(clone, "checkout", _DEFAULT)
        _commit_file(clone, "src/other.py", "main moved on")
        run_git(clone, "push", _REMOTE, _DEFAULT)
        run_git(clone, "checkout", "a")
        run_git(clone, "rebase", _DEFAULT)
        run_git(clone, "checkout", _DEFAULT)
        _merge(clone, "a")
        text = reland_advisory(_reading(clone), _DEFAULT) or ""
        assert "b carries a stale copy" in text
        assert "rebase b onto main before it lands" in text

    def test_capped_window_with_nothing_found_is_said(self, clone: Path) -> None:
        _topic(clone, "one", "src/one.py")
        _topic(clone, "two", "src/two.py")
        _commit_file(clone, "src/one.py", "different")
        text = reland_advisory(_reading(clone, cap=1), _DEFAULT) or ""
        assert "capped" in text
        assert "not compared" in text

    def test_nothing_to_say_is_none(self, clone: Path) -> None:
        _topic(clone)
        _merge(clone, "topic")
        assert reland_advisory(_reading(clone), _DEFAULT) is None

    def test_capped_window_with_a_refusal_leaves_the_cap_to_the_refusal(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "two", _DEFAULT)
        _commit_file(clone, "src/older.py", "older work")
        _commit_file(clone, "src/newer.py", "newer work")
        run_git(clone, "checkout", _DEFAULT)
        run_git(clone, "cherry-pick", "-x", "two")
        assert reland_advisory(_reading(clone, cap=1), _DEFAULT) is None


class TestDescribeRelandings:
    def test_names_copy_original_and_ref(self, clone: Path) -> None:
        original = _topic(clone)
        run_git(clone, "cherry-pick", "-x", "topic")
        copy = _sha(clone, "HEAD")
        text = describe_relandings(_reading(clone))
        assert f"{copy[:12]} re-lands {original[:12]} from topic under a new id" in text
        assert "merge topic instead" in text

    def test_capped_window_is_said(self, clone: Path) -> None:
        run_git(clone, "checkout", "-b", "two", _DEFAULT)
        _commit_file(clone, "src/older.py", "older work")
        _commit_file(clone, "src/newer.py", "newer work")
        run_git(clone, "checkout", _DEFAULT)
        run_git(clone, "cherry-pick", "-x", "two")
        text = describe_relandings(_reading(clone, cap=1))
        assert "re-lands" in text
        assert "window" in text
