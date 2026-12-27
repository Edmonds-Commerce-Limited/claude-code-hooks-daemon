"""Indexes that fall due together are rebuilt one after the other, from one whole listing (GitHub #1201)."""

import logging
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils import git_file_states
from claude_code_hooks_daemon.utils import protected_file_index as pfi
from claude_code_hooks_daemon.utils.git_file_states import ListingShare, scan_git_file_states
from claude_code_hooks_daemon.utils.protected_file_index import ProtectedFileIndex, index_for
from tests.support.git_fixtures import git_setup_timeout
from tests.support.git_fixtures import run_git as git

_FIRST = ("*.p1201a",)
_SECOND = ("*.p1201b",)


@pytest.fixture(name="repo")
def _repo(tmp_path: Path) -> Iterator[Path]:
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".gitignore").write_text("ignored/\n")
    (tmp_path / "kept.txt").write_text("x\n")
    folder = tmp_path / "ignored"
    folder.mkdir()
    (folder / "one.p1201a").write_text("x\n")
    (folder / "two.p1201b").write_text("x\n")
    (folder / "plain.txt").write_text("x\n")
    (folder / "link").symlink_to("one.p1201a")
    git(tmp_path, "add", ".gitignore", "kept.txt")
    yield tmp_path


def _listings(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Every git listing run from now on, by its arguments."""
    seen: list[tuple[str, ...]] = []
    plain, streamed = git_file_states.run_git, git_file_states.run_git_records

    def spy(root: Path, *args: str, **options: Any) -> object:
        seen.append(args)
        return plain(root, *args, **options)

    def stream_spy(root: Path, *args: str, **options: Any) -> object:
        seen.append(("streamed", *args))
        return streamed(root, *args, **options)

    monkeypatch.setattr(git_file_states, "run_git", spy)
    monkeypatch.setattr(git_file_states, "run_git_records", stream_spy)
    return seen


def _hold_stale(repo: Path, patterns: tuple[str, ...]) -> None:
    pfi.remember(
        ProtectedFileIndex(
            project_root=str(repo),
            patterns=patterns,
            files=(),
            built_at=time.monotonic() - pfi.REFRESH_AFTER_SECONDS - 1,
        )
    )


def test_a_shared_scan_says_what_a_scan_of_its_own_says(repo: Path) -> None:
    limit = git_setup_timeout()
    share = ListingShare()
    for patterns in (_FIRST, _SECOND, _FIRST):
        shared = scan_git_file_states(repo, limit, patterns, share)
        assert shared is not None
        assert shared == scan_git_file_states(repo, limit, patterns)
    assert share.whole is not None


def test_the_second_scan_of_a_share_runs_its_own_listing_only(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    share = ListingShare()
    assert scan_git_file_states(repo, git_setup_timeout(), _FIRST, share) is not None
    seen = _listings(monkeypatch)
    assert scan_git_file_states(repo, git_setup_timeout(), _SECOND, share) is not None
    assert len(seen) == 1
    assert _SECOND[0] in seen[0]


def test_two_refreshes_due_together_walk_the_ignored_files_as_seldom_as_possible(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hold_stale(repo, _FIRST)
    _hold_stale(repo, _SECOND)
    seen = _listings(monkeypatch)
    with pfi._refresh_turn:  # both are due before either of them starts to list
        index_for(repo, _FIRST)
        index_for(repo, _SECOND)
    pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)
    first, second = pfi.cached_index(repo, _FIRST), pfi.cached_index(repo, _SECOND)
    assert first is not None and second is not None
    assert {file.relpath for file in second.files} == {"ignored/two.p1201b"}
    assert {file.relpath for file in first.files} == {"ignored/one.p1201a", "ignored/link"}
    assert len([args for args in seen if "--others" in args and "--ignored" in args]) == 3
    assert not pfi._shares


def test_refreshes_do_not_overlap(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running, most = 0, 0
    counter = threading.Lock()
    real = pfi.build_index

    def counted(*args: Any) -> ProtectedFileIndex | None:
        nonlocal running, most
        with counter:
            running += 1
            most = max(most, running)
        try:
            return real(*args)
        finally:
            with counter:
                running -= 1

    monkeypatch.setattr(pfi, "build_index", counted)
    for patterns in (_FIRST, _SECOND):
        _hold_stale(repo, patterns)
    for patterns in (_FIRST, _SECOND):
        index_for(repo, patterns)
    pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)
    assert most == 1


def test_a_first_index_does_not_wait_for_a_refresh(repo: Path) -> None:
    with pfi._refresh_turn:
        assert index_for(repo, _FIRST) is None
        pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)
        assert pfi.cached_index(repo, _FIRST) is not None


def test_a_build_logs_how_long_it_took(repo: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger=pfi.__name__):
        index_for(repo, _FIRST)
        pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)
    assert any("built in" in record.getMessage() for record in caplog.records)


def test_a_refresh_that_joins_late_reads_the_listings_anew(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rounds that overlap must not hand the same listings on for ever."""
    second_reads, second_may_end = threading.Event(), threading.Event()
    real, clock = pfi.build_index, time.monotonic

    def held(root: Path, patterns: tuple[str, ...], share: ListingShare) -> object:
        built = real(root, patterns, share)
        if patterns == _SECOND:
            second_reads.set()
            assert second_may_end.wait(Timeout.INDEX_BUILD_WAIT)
        return built

    monkeypatch.setattr(pfi, "build_index", held)
    _hold_stale(repo, _FIRST)
    _hold_stale(repo, _SECOND)
    index_for(repo, _FIRST)
    index_for(repo, _SECOND)
    assert second_reads.wait(Timeout.INDEX_BUILD_WAIT)

    third = ("*.p1201c",)
    try:
        (repo / "later.p1201c").write_text("x\n")
        git(repo, "add", "-f", "later.p1201c")
        monkeypatch.setattr(time, "monotonic", lambda: clock() + pfi.REFRESH_AFTER_SECONDS)
        _hold_stale(repo, third)
        index_for(repo, third)
    finally:
        second_may_end.set()
    pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)

    index = pfi.cached_index(repo, third)
    assert index is not None
    assert [file.relpath for file in index.files] == ["later.p1201c"]
