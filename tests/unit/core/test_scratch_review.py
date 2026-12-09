"""The scratch-sweep review core: request, fixed prompt and request store (issue #608)."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.core.scratch_review import (
    DECISION_ARCHIVE,
    REVIEW_LIFETIME_HOURS,
    EntryDecision,
    EntryFacts,
    ReviewRefusedError,
    ReviewRequest,
    ReviewStore,
    ReviewVerdict,
    compose_prompt,
    entry_change,
    entry_git_state,
    new_request,
    review_expired,
)
from claude_code_hooks_daemon.core.scratch_review_markers import PROMPT_MARKER, prompt_nonce
from tests.support.scratch_tree import commit_file, git

_BASE = EntryFacts(
    name="old-copy",
    verdict="DISPOSABLE",
    size_bytes=2048,
    files=3,
    directories=1,
    age_hours=120.0,
    idle_hours=96.0,
    referenced=False,
    git="no repository",
    stamp=(1, 2, 3),
)


def _facts(name: str = "old-copy", **overrides: Any) -> EntryFacts:
    return dataclasses.replace(_BASE, name=name, **overrides)


class TestNewRequest:
    def test_the_prompt_starts_with_the_nonce_and_its_digest_is_recorded(self) -> None:
        request, prompt = new_request(
            "untracked/scratch", "old worktree copies", (_facts(),), now=1000.0
        )
        assert prompt.startswith(PROMPT_MARKER)
        assert prompt_nonce(prompt) == request.request_id
        assert request.prompt_sha256 == ReviewRequest.digest(prompt)

    def test_the_prompt_names_every_fact_of_every_entry(self) -> None:
        entries = (
            _facts("alpha", git="clean checkout at abc1234 on main"),
            _facts("beta"),
        )
        _request, prompt = new_request("untracked/scratch", "stale", entries, now=1.0)
        for expected in (
            "untracked/scratch/alpha",
            "untracked/scratch/beta",
            "2048 bytes in 3 files, 1 directories",
            "age: 120.0 h; idle: 96.0 h",
            "referenced by a tracked file: no",
            "git: clean checkout at abc1234 on main",
            "DISPOSABLE",
            "stale",
        ):
            assert expected in prompt
        assert prompt.rstrip().endswith("END SCRATCH-SWEEP VERDICT")

    def test_the_prompt_is_a_pure_function_of_the_request(self) -> None:
        request, prompt = new_request("untracked/scratch", "r", (_facts(),), now=5.0)
        assert compose_prompt(request) == prompt

    @pytest.mark.parametrize("reason", ["", "   ", "line\nbreak", "x" * 1001])
    def test_an_unusable_reason_is_refused(self, reason: str) -> None:
        with pytest.raises(ReviewRefusedError):
            new_request("untracked/scratch", reason, (_facts(),), now=1.0)

    def test_no_entries_is_refused(self) -> None:
        with pytest.raises(ReviewRefusedError):
            new_request("untracked/scratch", "r", (), now=1.0)

    def test_a_repeated_entry_is_refused(self) -> None:
        with pytest.raises(ReviewRefusedError):
            new_request("untracked/scratch", "r", (_facts("a"), _facts("a")), now=1.0)

    @pytest.mark.parametrize("name", ["a/b", "..", "a\nb", ""])
    def test_an_unsafe_entry_name_is_refused(self, name: str) -> None:
        with pytest.raises(ReviewRefusedError):
            new_request("untracked/scratch", "r", (_facts(name),), now=1.0)


class TestReviewStore:
    def test_a_saved_request_reads_back_equal(self, tmp_path: Path) -> None:
        store = ReviewStore(tmp_path / "review")
        request, _prompt = new_request("untracked/scratch", "r", (_facts(),), now=7.0)
        store.save_request(request)
        assert store.read_request(request.request_id) == request

    def test_an_unknown_request_reads_as_none(self, tmp_path: Path) -> None:
        assert ReviewStore(tmp_path).read_request("0" * 32) is None

    def test_a_malformed_id_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ReviewRefusedError):
            ReviewStore(tmp_path).read_request("../escape")

    def test_a_request_is_never_overwritten(self, tmp_path: Path) -> None:
        store = ReviewStore(tmp_path)
        request, _prompt = new_request("untracked/scratch", "r", (_facts(),), now=7.0)
        store.save_request(request)
        with pytest.raises(ReviewRefusedError):
            store.save_request(request)


_LIFETIME_SECONDS = REVIEW_LIFETIME_HOURS * Timeout.SECONDS_PER_HOUR


class TestReviewExpiry:
    def test_a_request_inside_its_lifetime_holds(self) -> None:
        request, _prompt = new_request("untracked/scratch", "stale", (_facts(),), now=1000.0)
        assert not review_expired(request, now=1000.0 + _LIFETIME_SECONDS)

    def test_a_request_past_its_lifetime_has_expired(self) -> None:
        request, _prompt = new_request("untracked/scratch", "stale", (_facts(),), now=1000.0)
        assert review_expired(request, now=1001.0 + _LIFETIME_SECONDS)


class TestEntryChange:
    def test_an_entry_only_older_now_is_unchanged(self) -> None:
        later = _facts(idle_hours=_BASE.idle_hours + 2.0)
        hours = 2.0 * Timeout.SECONDS_PER_HOUR
        assert entry_change(_BASE, later, reviewed_at=1000.0, now=1000.0 + hours) == ""

    @pytest.mark.parametrize(
        ("overrides", "named"),
        [
            ({"size_bytes": 4096}, "bytes"),
            ({"files": 4}, "files"),
            ({"directories": 2}, "directories"),
            ({"git": "clean checkout at abc1234 on main"}, "git state"),
        ],
    )
    def test_a_changed_count_or_git_state_is_named(
        self, overrides: dict[str, Any], named: str
    ) -> None:
        why = entry_change(_BASE, _facts(**overrides), reviewed_at=1000.0, now=1000.0)
        assert named in why

    def test_a_write_after_the_review_is_a_change(self) -> None:
        written = _facts(idle_hours=0.0)
        assert "written to" in entry_change(_BASE, written, reviewed_at=1000.0, now=1000.0)


def _verdict_for(request_id: str) -> ReviewVerdict:
    return ReviewVerdict(
        request_id=request_id,
        decisions=(EntryDecision("old-copy", DECISION_ARCHIVE, "judged"),),
        session_id="s",
        agent_id="a",
        models=("claude-opus-5-5",),
        reply_sha256="0" * 64,
        recorded_at=0.0,
    )


class TestReviewStorePrune:
    def test_every_record_of_an_expired_request_is_removed(self, tmp_path: Path) -> None:
        store = ReviewStore(tmp_path)
        old, _prompt = new_request("untracked/scratch", "stale", (_facts(),), now=1000.0)
        store.save_request(old)
        assert store.create_verdict(_verdict_for(old.request_id))
        assert store.create_applied(old.request_id, {}, 1000.0)
        store.withdraw(old.request_id)
        removed = store.prune(now=1001.0 + _LIFETIME_SECONDS)
        assert removed == 3
        assert store.read_request(old.request_id) is None
        assert store.read_applied(old.request_id) is None
        assert not store.withdrawn(old.request_id)

    def test_a_live_request_is_kept(self, tmp_path: Path) -> None:
        store = ReviewStore(tmp_path)
        live, _prompt = new_request("untracked/scratch", "stale", (_facts(),), now=1000.0)
        store.save_request(live)
        assert store.create_verdict(_verdict_for(live.request_id))
        assert store.prune(now=1000.0 + _LIFETIME_SECONDS) == 0
        assert store.read_request(live.request_id) == live
        assert store.read_verdict(live.request_id) is not None

    def test_an_orphaned_record_older_than_the_lifetime_is_removed(self, tmp_path: Path) -> None:
        store = ReviewStore(tmp_path)
        orphan = "a" * 32
        assert store.create_verdict(_verdict_for(orphan))
        written = (tmp_path / "verdicts" / f"{orphan}.json").stat().st_mtime
        assert store.prune(now=written + _LIFETIME_SECONDS - 1.0) == 0
        assert store.prune(now=written + _LIFETIME_SECONDS + 1.0) == 1
        assert store.read_verdict(orphan) is None

    def test_an_empty_store_prunes_nothing(self, tmp_path: Path) -> None:
        assert ReviewStore(tmp_path / "absent").prune(now=1.0) == 0


class TestEntryGitState:
    def test_a_plain_directory_has_no_repository(self, tmp_path: Path) -> None:
        (tmp_path / "plain").mkdir()
        assert entry_git_state(tmp_path / "plain") == "no repository at the entry's top"

    def test_a_clean_repository_names_its_head_and_branch(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        sha = commit_file(repo, "a.txt", "a")
        state = entry_git_state(repo)
        assert f"HEAD {sha[:12]}" in state
        assert "branch main" in state
        assert "clean" in state

    def test_a_dirty_repository_counts_its_changes(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        commit_file(repo, "a.txt", "a")
        (repo / "a.txt").write_text("changed")
        (repo / "new.txt").write_text("new")
        assert "2 uncommitted path(s)" in entry_git_state(repo)
