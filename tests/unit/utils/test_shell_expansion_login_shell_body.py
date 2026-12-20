"""``$SHELL -c BODY`` and ``sg GROUP -c BODY`` hand BODY to a shell that reads it again.

GitHub #938 guard-branch review: ``bash -c cat\\ d/\\*`` had its body read as a
nested command, while ``$SHELL -c cat\\ d/\\*`` and ``sg staff -c cat\\ d/\\*``
did not, so an escaped glob there was judged differently from the quoted form.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.shell_expansion import iter_normalised_shell_words

_BODY = r"cat\ d/\*"
_NESTED = ["cat", "d/*"]


@pytest.mark.parametrize(
    "prefix",
    ["bash -c", "$SHELL -c", "${SHELL} -c", '"$SHELL" -c', '"${SHELL}" -c', "sg staff -c"],
)
def test_the_body_is_read_as_a_nested_command(prefix: str) -> None:
    words = list(iter_normalised_shell_words(f"{prefix} {_BODY}"))
    assert words[-2:] == _NESTED


@pytest.mark.parametrize("command", ["'$SHELL' -c cat\\ d/\\*", "echo $SHELL -c cat\\ d/\\*"])
def test_a_literal_or_argument_shell_variable_is_not_a_shell(command: str) -> None:
    assert list(iter_normalised_shell_words(command))[-2:] != _NESTED
