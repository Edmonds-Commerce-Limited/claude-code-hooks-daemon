"""The per-prompt scratch step rides on every prompt, outside the hygiene interval (Plan 00665).

A session whose prompts all fall inside another session's interval is never reached by the
interval-gated runner, so the handler records its sighting and makes its day directory itself.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tests.support.ladder_repo import init_repo

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner
from claude_code_hooks_daemon.core.branch_ladder import LadderThrottle, PressureCache
from claude_code_hooks_daemon.core.scratch_ttl_runner import (
    RECORD_NAME,
    SIGHTINGS_NAME,
    run_ttl_scratch,
)
from claude_code_hooks_daemon.handlers.user_prompt_submit.branch_pool_pressure_prompt import (
    BranchPoolPressurePromptHandler,
)

_MIDNIGHT = 1_799_971_200.0  # 2027-01-15T00:00:00Z
_T0 = _MIDNIGHT + 43_200.0
_HOUR = 3_600.0
_SESSION_A = "a" * 8
_SESSION_B = "b" * 8
_PREFIX = "Your scratch directory for today: "


class _Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def _prompting_handler(
    tmp_path: Path, clock: _Clock
) -> tuple[BranchPoolPressurePromptHandler, Path]:
    """A handler whose hygiene runner never runs (another session's run holds the interval)."""
    root = init_repo(tmp_path)
    scratch = root / "untracked" / "scratch"
    scratch.mkdir(parents=True)
    handler = BranchPoolPressurePromptHandler()
    handler._branches = BranchesConfig(wip=BranchWipConfig(cap=10, creation_grace=2))
    handler._project_root_override = root
    handler._throttle = LadderThrottle()
    handler._cache = PressureCache(ttl=0.0)
    handler._clock = clock
    handler._hygiene = HygieneRunner(
        sweep=lambda repo, config: HandoverRemoval(), start=lambda job: None, clock=lambda: 0.0
    )
    return handler, scratch


def _prompt(session: str) -> dict[str, Any]:
    return {"session_id": session, "prompt": "hello"}


class TestPerPromptScratchStep:
    def test_a_session_inside_anothers_interval_is_sighted_and_kept(self, tmp_path: Path) -> None:
        clock = _Clock(_T0)
        handler, scratch = _prompting_handler(tmp_path, clock)
        handler.matches(_prompt(_SESSION_A))  # A's run now holds the interval
        handler.matches(_prompt(_SESSION_B))
        clock.now = _T0 + 24 * _HOUR
        handler.matches(_prompt(_SESSION_B))
        first, _second = sorted((scratch / "ttl-24h").glob(f"*-{_SESSION_B}"))

        run_ttl_scratch(
            scratch,
            (),
            now=_T0 + 25 * _HOUR,
            session_id=_SESSION_A,
            record=scratch.parent / RECORD_NAME,
            events=scratch.parent / "events.jsonl",
            sightings=scratch.parent / SIGHTINGS_NAME,
        )

        assert first.is_dir()

    def test_a_first_prompt_of_a_new_utc_day_announces_its_new_directory(
        self, tmp_path: Path
    ) -> None:
        clock = _Clock(_MIDNIGHT + 23 * _HOUR)
        handler, scratch = _prompting_handler(tmp_path, clock)
        handler.matches(_prompt(_SESSION_A))
        handler.matches(_prompt(_SESSION_B))
        handler.handle(_prompt(_SESSION_B))
        clock.now = _MIDNIGHT + 25 * _HOUR

        assert handler.matches(_prompt(_SESSION_B)) is True
        lines = list(handler.handle(_prompt(_SESSION_B)).context or [])

        announced = [line for line in lines if line.startswith(_PREFIX)]
        assert len(announced) == 1
        assert "-s-20270116-" in announced[0]
        assert Path(announced[0].removeprefix(_PREFIX)).is_dir()
        assert len(list((scratch / "ttl-24h").glob(f"*-{_SESSION_B}"))) == 2

    def test_a_prompt_with_no_scratch_root_does_nothing(self, tmp_path: Path) -> None:
        handler, scratch = _prompting_handler(tmp_path, _Clock(_T0))
        scratch.rmdir()
        assert handler.matches(_prompt(_SESSION_B)) is False
        assert not scratch.exists()
