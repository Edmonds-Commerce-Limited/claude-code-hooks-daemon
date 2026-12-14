"""A background hygiene run started by one test must not run into the next one.

``branch_pool_pressure_prompt.matches()`` starts a background run on the project root.
Left running past its test, the run calls git through ``subprocess.run`` while a later
test has that patched with a finite ``side_effect`` list, and drains it (StopIteration
at that test's setup, only under load). ``tests/conftest.py`` joins the thread at teardown.
The two tests below run in file order: the first leaves a slow run behind, the second
fails unless the first one's teardown waited for it.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import HygieneRunner
from claude_code_hooks_daemon.handlers.user_prompt_submit.branch_pool_pressure_prompt import (
    BranchPoolPressurePromptHandler,
)
from tests.support.real_repo_fence import HYGIENE_THREAD_NAME

_SLOW_SECONDS = 0.5


def _slow(*_args: Any) -> HandoverRemoval:
    time.sleep(_SLOW_SECONDS)
    return HandoverRemoval()


def test_first_leaves_a_slow_hygiene_run_behind(project_context: Path) -> None:
    """The handler starts a run that is still going when the test body ends."""
    handler = BranchPoolPressurePromptHandler()
    handler._hygiene = HygieneRunner(owner=_slow, sweep=_slow)
    handler.matches({})
    assert HYGIENE_THREAD_NAME in [t.name for t in threading.enumerate()]


def test_second_starts_with_no_hygiene_run_alive() -> None:
    """The previous test's run was joined at its teardown."""
    assert HYGIENE_THREAD_NAME not in [t.name for t in threading.enumerate()]
