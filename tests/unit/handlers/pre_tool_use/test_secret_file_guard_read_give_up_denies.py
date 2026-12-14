"""A Read or NotebookEdit the guard cannot judge is denied.

A Read names one path. When the guard cannot judge that path (its own deadline,
a size limit, unparsable text or an internal error), the path was not judged, so
the call is denied, as for a Write or Edit. With no protected pattern configured
there is nothing to find.
"""

from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import SecretFileGuardHandler
from claude_code_hooks_daemon.utils import protected_file_index, shell_expansion
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

SECRET_MESSAGE = "a message that must never reach the reason"
_PATH_FIELD = {"Read": "file_path", "NotebookEdit": "notebook_path"}


@pytest.fixture(autouse=True)
def _fresh_state():
    reset_data_layer()
    protected_file_index.reset_index_cache()
    yield
    protected_file_index.reset_index_cache()
    reset_data_layer()


def _raise(error: type[Exception]) -> Any:
    def raiser(*_args: object, **_kwargs: object) -> None:
        raise error(SECRET_MESSAGE)

    return raiser


def _call(tool: str) -> dict[str, Any]:
    return {"tool_name": tool, "tool_input": {_PATH_FIELD[tool]: "/proj/ordinary.txt"}}


@pytest.mark.parametrize("tool", ["Read", "NotebookEdit"])
@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (TimeoutError, "the scan deadline passed"),
        (ValueError, "an internal error (ValueError)"),
        (shell_expansion.TooManyToEnumerateError, "the scan reached a size limit"),
        (shell_expansion.UnresolvableBraceQuotingError, "the command could not be parsed"),
    ],
)
def test_a_read_the_guard_cannot_judge_is_denied(
    monkeypatch: pytest.MonkeyPatch, tool: str, error: type[Exception], expected: str
) -> None:
    monkeypatch.setattr(sfm, "protecting_pattern", _raise(error))
    handler = SecretFileGuardHandler()
    hook_input = _call(tool)
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    assert result.decision == Decision.DENY
    reason = str(result.reason)
    assert expected in reason
    assert "could not tell whether the file is protected" in reason
    assert SECRET_MESSAGE not in reason


def test_a_read_with_no_protected_pattern_has_nothing_to_find(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    handler = SecretFileGuardHandler()
    monkeypatch.setattr(handler, "_patterns", lambda: ())
    assert handler._gave_up_finding_or_advisory(_call("Read"), "the scan deadline passed") is None
