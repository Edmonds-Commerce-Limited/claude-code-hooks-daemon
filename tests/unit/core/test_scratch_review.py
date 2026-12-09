"""The scratch-sweep review core: request, fixed prompt and request store (issue #608)."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core.scratch_review import (
    EntryFacts,
    ReviewRefusedError,
    ReviewRequest,
    ReviewStore,
    compose_prompt,
    entry_git_state,
    new_request,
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
