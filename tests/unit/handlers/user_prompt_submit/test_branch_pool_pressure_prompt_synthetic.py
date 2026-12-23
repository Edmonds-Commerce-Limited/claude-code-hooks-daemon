"""The per-prompt scratch step skips synthetic events and never skips a real prompt (Plan 00665 F1).

A probe or harness UserPromptSubmit stands for no session: it must not write a sighting record or
make a day directory. A real prompt the ladder has nothing to say about still does both, because
the step runs in ``matches()`` whatever ``due`` is.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.support.ladder_repo import init_repo

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner
from claude_code_hooks_daemon.core.branch_ladder import LadderThrottle, PressureCache
from claude_code_hooks_daemon.core.scratch_ttl_runner import SIGHTINGS_NAME
from claude_code_hooks_daemon.daemon.synthetic_traffic import (
    PROBE_CLASS_SOURCES,
    SYNTHETIC_SOURCE_FIELD,
)
from claude_code_hooks_daemon.handlers.user_prompt_submit.branch_pool_pressure_prompt import (
    BranchPoolPressurePromptHandler,
)

_T0 = 1_799_971_200.0 + 43_200.0
_HOUR = 3_600.0
_SESSION = "c" * 8


class _Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class _CountingRunner(HygieneRunner):
    """A hygiene runner that counts its kicks and runs nothing."""

    kicks = 0

    def kick(self, repo: Path, config: BranchesConfig, session_id: str | None = None) -> None:
        type(self).kicks += 1


def _handler(
    tmp_path: Path, clock: _Clock
) -> tuple[BranchPoolPressurePromptHandler, Path, _CountingRunner]:
    root = init_repo(tmp_path)
    scratch = root / "untracked" / "scratch"
    scratch.mkdir(parents=True)
    runner = _CountingRunner()
    _CountingRunner.kicks = 0
    handler = BranchPoolPressurePromptHandler()
    handler._branches = BranchesConfig(wip=BranchWipConfig(cap=10, creation_grace=2))
    handler._project_root_override = root
    handler._throttle = LadderThrottle()
    handler._cache = PressureCache(ttl=0.0)
    handler._clock = clock
    handler._hygiene = runner
    return handler, scratch, runner


def _prompt() -> dict[str, Any]:
    return {"session_id": _SESSION, "prompt": "hello"}


def _synthetic() -> dict[str, Any]:
    return {**_prompt(), SYNTHETIC_SOURCE_FIELD: sorted(PROBE_CLASS_SOURCES)[0]}


def test_a_not_due_real_prompt_still_records_its_sighting_and_announces_a_new_day_dir(
    tmp_path: Path,
) -> None:
    clock = _Clock(_T0)
    handler, scratch, _runner = _handler(tmp_path, clock)
    sightings = scratch.parent / SIGHTINGS_NAME

    assert handler.matches(_prompt()) is True  # the new directory is announced
    first = sightings.read_text(encoding="utf-8")
    clock.now = _T0 + _HOUR
    handler.handle(_prompt())

    assert handler.matches(_prompt()) is False  # nothing due: no ladder line, no announcement
    assert sightings.read_text(encoding="utf-8") != first
    assert len(list((scratch / "ttl-24h").glob(f"*-{_SESSION}"))) == 1
    clock.now = _T0 + 25 * _HOUR
    assert handler.matches(_prompt()) is True  # a new UTC day is announced again
    assert len(list((scratch / "ttl-24h").glob(f"*-{_SESSION}"))) == 2


def test_a_synthetic_prompt_writes_no_sighting_makes_no_dir_and_kicks_nothing(
    tmp_path: Path,
) -> None:
    handler, scratch, _runner = _handler(tmp_path, _Clock(_T0))

    assert handler.matches(_synthetic()) is False

    assert not (scratch.parent / SIGHTINGS_NAME).exists()
    assert not (scratch / "ttl-24h").exists()
    assert _CountingRunner.kicks == 0
