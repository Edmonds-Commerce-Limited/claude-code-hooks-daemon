"""The background clean-up keeps out of the way of other work (GitHub #1201)."""

import logging
import threading
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import branch_hygiene_runner as runner
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.scratch_ttl_runner import TtlRunResult
from claude_code_hooks_daemon.utils import git_repo


def _run(repo: Path, scratch: runner.ScratchStep) -> None:
    """One whole run, in this thread, whose other steps do nothing."""
    runner.HygieneRunner(
        sweep=lambda repo, config: HandoverRemoval(),
        owner=lambda repo, config, session: HandoverRemoval(),
        scratch=scratch,
        prune=lambda repo: (),
        record=lambda repo: None,
        reapable=lambda repo, config, skip: 0,
        start=lambda job: job(),
    ).kick(repo, BranchesConfig())


def test_git_of_the_scratch_sweep_gives_way_and_later_git_does_not(tmp_path: Path) -> None:
    seen: list[bool] = []

    def step(repo: Path, session: str | None) -> TtlRunResult:
        seen.append(git_repo._YIELDING.get())
        return TtlRunResult()

    _run(tmp_path, step)
    assert seen == [True]
    assert not git_repo._YIELDING.get()


def test_a_sweep_that_removed_nothing_is_in_the_log(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=runner.__name__):
        _run(tmp_path, lambda repo, session: TtlRunResult())
    lines = [record.getMessage() for record in caplog.records if "sweep" in record.getMessage()]
    assert len(lines) == 2
    assert lines[0].endswith("started")
    assert lines[1].endswith("0 removed")


def test_the_start_is_spread_over_some_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    delays = set()
    for micros in (0, 7_000, 19_999_000, 20_000_000):
        monkeypatch.setattr(runner.time, "time_ns", lambda now=micros: now * 1000)
        delays.add(runner._start_delay())
    assert min(delays) == 0
    assert max(delays) < runner.START_SPREAD_SECONDS
    assert len(delays) == 3


def test_a_run_waits_for_its_delay_and_then_does_its_work(monkeypatch: pytest.MonkeyPatch) -> None:
    waited: list[float] = []
    monkeypatch.setattr(runner, "_start_delay", lambda: 3.5)
    monkeypatch.setattr(runner.time, "sleep", waited.append)
    done = threading.Event()
    runner._background(done.set)
    assert done.wait(Timeout.INDEX_BUILD_WAIT)
    assert waited == [3.5]
