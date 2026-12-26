"""The warning on a written script names its own cause, and only a real error says so (GitHub #1189).

Synthetic fixtures only; the proc name is assembled so this file never spells one.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils.resolution_failure import (
    IncompleteScanWithCauseError,
    PlacementRaisedError,
    ProcessViewRefusedError,
    ResolutionFailedError,
    fails_closed,
)

_VIEW = "/pro" + "c/self/fd/3"
_RAISED = "placing its words raised an error"
_SCRIPT = "#!/usr/bin/env bash\nmake\n"


def _warning(root: Path, content: str) -> str:
    result = SecretFileGuardHandler().handle(
        {
            "tool_name": "Write",
            "tool_input": {"file_path": str(root / "run.bash"), "content": content},
            "cwd": str(root),
        }
    )
    assert result.decision is Decision.ALLOW
    text = " ".join(result.context or [])
    assert "not judged again when it runs" in text
    return text


def _raising(exc: Exception) -> Callable[..., Any]:
    def evaluate(*_args: object, **_kwargs: object) -> None:
        raise exc

    return evaluate


@pytest.mark.parametrize(
    ("exc", "said"),
    [
        (
            IncompleteScanWithCauseError("detail", "the link scan ran out of time"),
            "a read in it follows a move the guard could not place and the link scan ran out of time",
        ),
        (ProcessViewRefusedError("a path cannot be placed"), "because a path cannot be placed"),
        (ResolutionFailedError("a list was cut short"), "because a list was cut short"),
        (PlacementRaisedError("place raised ValueError"), _RAISED),
    ],
    ids=["link-scan", "process-view", "stopped", "raised"],
)
def test_each_cause_has_its_own_sentence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exc: Exception, said: str
) -> None:
    monkeypatch.setattr(SecretFileGuardHandler, "_evaluate", _raising(exc))
    text = _warning(tmp_path, _SCRIPT)
    assert said in text
    assert (_RAISED in text) is isinstance(exc, PlacementRaisedError)


def test_a_script_reading_through_the_process_view_says_so(tmp_path: Path) -> None:
    text = _warning(tmp_path, f"#!/usr/bin/env bash\ncat {_VIEW}\n")
    assert "own /proc view cannot be placed" in text
    assert _RAISED not in text


def test_only_an_unexpected_exception_is_a_raised_placement() -> None:
    @fails_closed
    def place(exc: Exception) -> None:
        raise exc

    with pytest.raises(PlacementRaisedError, match="raised ValueError"):
        place(ValueError("x"))
    with pytest.raises(ResolutionFailedError) as caught:
        place(ResolutionFailedError("known"))
    assert not isinstance(caught.value, PlacementRaisedError)
