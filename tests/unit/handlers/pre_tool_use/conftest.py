"""No verdict in this directory depends on how fast the host is.

The read guards stop judging a command after a limit measured on the real clock and then
take the cautious answer, so a test that expects "allowed" failed on a slow runner. Every
test here runs with those limits out of reach. A test about a limit being hit sets it, or
moves the clock (``tests.evaluation_deadlines.jump_clock``); one that needs the production
values asks for them (``restore_production_deadlines``).
"""

from __future__ import annotations

import pytest
from tests.evaluation_deadlines import lengthen_deadlines

#: Finite, so a guard that never ends still fails its test instead of hanging the job.
_LIMIT_SECONDS = 60.0


@pytest.fixture(autouse=True)
def _limits_out_of_reach(monkeypatch: pytest.MonkeyPatch) -> None:
    lengthen_deadlines(monkeypatch, _LIMIT_SECONDS)
