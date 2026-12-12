"""The recursive-read evaluation runs against one deadline: past it the command is denied.

Exceeding it is a deny with a rephrase hint, never an allow and never a run past
the hook's own timeout. Synthetic fixtures only (see
``test_secret_file_guard_certain_roots``).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _REPHRASE,
    _judge,
    project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.utils import recursive_search

_ = project

#: A nested shell body the evaluation walks into, reaching nothing protected.
_HANDED_BODY = "bash -c 'grep -R foo src'"


def test_passing_the_deadline_denies(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _judge(_HANDED_BODY, project)[0] == Decision.ALLOW
    monkeypatch.setattr(recursive_search, "EVALUATION_DEADLINE_SECONDS", -1.0)
    decision, reason = _judge(_HANDED_BODY, project)
    assert decision == Decision.DENY
    assert _REPHRASE in reason


def test_passing_the_deadline_denies_a_plain_read_too(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recursive_search, "EVALUATION_DEADLINE_SECONDS", -1.0)
    assert _judge("grep -R foo src", project)[0] == Decision.DENY


def test_the_production_deadline_is_half_a_second_and_passing_it_denies(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert recursive_search.EVALUATION_DEADLINE_SECONDS == 0.5
    readings = iter(range(1_000_000))
    # A clock that moves on 0.3 s at every reading: the third reading is past 0.5 s.
    monkeypatch.setattr(recursive_search.time, "monotonic", lambda: next(readings) * 0.3)
    assert _judge("grep -R foo src/", project)[0] == Decision.DENY
