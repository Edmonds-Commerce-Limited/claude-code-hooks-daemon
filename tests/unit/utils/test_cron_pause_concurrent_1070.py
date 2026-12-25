"""Two cron pauses recorded at the same moment both stand (GitHub #1070).

The store was read, changed and written back with nothing holding the three together, so
the second writer dropped the first one's pause while both reported success.
"""

import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import cron_pause
from claude_code_hooks_daemon.utils.cron_pause import (
    CRON_PAUSES_FILENAME,
    CronPause,
    read_pauses,
    record_pause,
    remove_pause,
)

_SESSION = "pause-session-1"
_NOW = 1_000_000.0
#: How long the first reader waits for a second one, which a lock keeps out.
_MEET_SECONDS = 0.5


def _pause(job_id: str) -> CronPause:
    return CronPause(job_id=job_id, session_id=_SESSION, reason="for now", recorded_at=_NOW)


def _together(monkeypatch: pytest.MonkeyPatch, *actions: Callable[[], object]) -> None:
    """Run ``actions`` in threads that meet right after reading the store, if they can."""
    meeting = threading.Barrier(len(actions))

    def read_then_meet(path: Path) -> list[CronPause]:
        found = read_pauses(path)
        try:
            meeting.wait(timeout=_MEET_SECONDS)
        except threading.BrokenBarrierError:
            return found
        return found

    monkeypatch.setattr(cron_pause, "read_pauses", read_then_meet)
    threads = [threading.Thread(target=action) for action in actions]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def test_two_pauses_at_once_are_both_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / CRON_PAUSES_FILENAME
    _together(
        monkeypatch,
        lambda: record_pause(path, _pause("one"), now=_NOW),
        lambda: record_pause(path, _pause("two"), now=_NOW),
    )
    assert {pause.job_id for pause in read_pauses(path)} == {"one", "two"}


def test_a_resume_beside_a_pause_loses_neither(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / CRON_PAUSES_FILENAME
    record_pause(path, _pause("one"), now=_NOW)
    _together(
        monkeypatch,
        lambda: remove_pause(path, job_id="one", session_id=_SESSION, now=_NOW),
        lambda: record_pause(path, _pause("two"), now=_NOW),
    )
    assert {pause.job_id for pause in read_pauses(path)} == {"two"}


def test_a_resume_with_no_store_makes_no_file(tmp_path: Path) -> None:
    path = tmp_path / "none" / CRON_PAUSES_FILENAME
    assert remove_pause(path, job_id="one", session_id=_SESSION, now=_NOW) is None
    assert not path.parent.exists()
