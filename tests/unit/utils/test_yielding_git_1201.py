"""Git that nobody waits for runs at low priority (GitHub #1201)."""

import os
import shutil
import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils import git_repo
from claude_code_hooks_daemon.utils import protected_file_index as pfi
from claude_code_hooks_daemon.utils.git_repo import run_git, run_git_records, yielding_git
from tests.support.git_fixtures import git_setup_timeout

_PATTERNS = ("*.p1201c",)
_PRIORITY = ("-c", "alias.priority=!nice", "priority")


@pytest.fixture(name="repo")
def _repo(tmp_path: Path) -> Path:
    assert run_git(tmp_path, "init", "-q", timeout=git_setup_timeout()).returncode == 0
    return tmp_path


def _priority_of_git(repo: Path) -> int:
    result = run_git(repo, *_PRIORITY, timeout=git_setup_timeout())
    assert result.returncode == 0, result.stderr
    return int(result.stdout)


def test_git_inside_the_block_gives_way_and_the_daemon_does_not(repo: Path) -> None:
    own = os.nice(0)
    assert _priority_of_git(repo) == own
    with yielding_git():
        assert _priority_of_git(repo) == min(own + 10, 19)
        assert os.nice(0) == own
    assert _priority_of_git(repo) == own


def test_a_streamed_listing_gives_way_too(repo: Path) -> None:
    seen: list[bytes] = []
    script = "alias.priority=!printf '%s\\0' \"$(nice)\""
    with yielding_git():
        status = run_git_records(
            repo, "-c", script, "priority", on_record=seen.append, timeout=git_setup_timeout()
        )
    assert status == 0
    assert [int(record) for record in seen] == [min(os.nice(0) + 10, 19)]


def test_git_runs_as_always_where_there_is_no_nice(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with yielding_git():
        assert git_repo._git_argv(repo, ["status"])[0] == "git"


def _refresh_was_polite(repo: Path, monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    polite: list[bool] = []

    def failing(*args: object) -> None:
        polite.append(git_repo._YIELDING.get())

    monkeypatch.setattr(pfi, "build_index", failing)
    pfi.index_for(repo, _PATTERNS)
    pfi.wait_for_builds(timeout=Timeout.INDEX_BUILD_WAIT)
    return polite


def _hold_stale(repo: Path) -> None:
    built = time.monotonic() - pfi.REFRESH_AFTER_SECONDS - 1
    pfi.remember(
        pfi.ProtectedFileIndex(project_root=str(repo), patterns=_PATTERNS, files=(), built_at=built)
    )


def test_a_refresh_gives_way(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _hold_stale(repo)
    assert _refresh_was_polite(repo, monkeypatch) == [True]


def test_a_refresh_after_a_failed_one_does_not(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _hold_stale(repo)
    earlier = time.monotonic() - pfi.RETRY_AFTER_FAILURE_SECONDS - 1
    monkeypatch.setitem(pfi._failed_at, pfi._key(repo, _PATTERNS), earlier)
    assert _refresh_was_polite(repo, monkeypatch) == [False]


def test_a_first_index_does_not_give_way(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _refresh_was_polite(repo, monkeypatch) == [False]
