"""GitHub #1075: each substitution in a command is read as a command of its own.

Two substitutions in one ``echo`` were read as one body, from the first ``$(`` to the
last ``)``, so an option of the second command became an option of the first: a
``--date=short`` of ``git log`` made the ``grep`` before it a recursive read. The
inverse tests keep a real recursive read refused wherever the substitution stands.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import project
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_not_judged_1075 import _said

from claude_code_hooks_daemon.core import Decision

_ = project

_COUNT = "grep -c x README.md"
_DATED = "git log -1 --date=short"
#: A recursive read of the folder that holds the protected file.
_READS_ALL = "grep -r x x"

_ALLOWED = {
    "grep-then-dated-log": f'echo "$({_COUNT}) $({_DATED})"',
    "with-a-format-too": f'echo "$({_COUNT}) $({_DATED} --format=%cd)"',
    "two-quoted-words": f'echo "$({_COUNT})" "$({_DATED})"',
    "unquoted": f"echo $({_COUNT}) $({_DATED})",
    "backticks": f'echo "`{_COUNT}` `{_DATED}`"',
    "dated-log-first": f'echo "$({_DATED}) $({_COUNT})"',
    "a-pipe-inside": f'echo "$(git status --porcelain | {_COUNT}) $({_DATED})"',
}

_REFUSED = {
    "alone": f'echo "$({_READS_ALL})"',
    "first-of-two": f'echo "$({_READS_ALL}) $({_DATED})"',
    "second-of-two": f'echo "$({_DATED}) $({_READS_ALL})"',
    "middle-of-three": f'echo "$({_COUNT}) $({_READS_ALL}) $({_DATED})"',
    "nested": f'echo "$({_COUNT}) $(echo "$({_READS_ALL})")"',
    "backticks-after-a-substitution": f'echo "$({_COUNT}) `{_READS_ALL}`"',
    "substitution-after-backticks": f'echo "`{_COUNT}` $({_READS_ALL})"',
    "in-single-quotes-run-by-eval": f"eval 'echo $({_COUNT}) $({_READS_ALL})'",
    "in-single-quotes-run-by-a-shell": f"bash -c 'echo $({_COUNT}) $({_READS_ALL})'",
    "a-close-paren-in-quotes": f"echo \"$(echo ')') $({_READS_ALL})\"",
    "after-arithmetic": f'echo "$((1 + 2)) $({_READS_ALL})"',
}


@pytest.mark.parametrize("command", _ALLOWED.values(), ids=_ALLOWED.keys())
def test_an_option_of_one_substitution_is_not_read_as_an_option_of_another(
    project: Path, command: str
) -> None:
    decision, said = _said(command, project)
    assert decision is Decision.ALLOW, said
    assert "could NOT fully judge" not in said, said


@pytest.mark.parametrize("command", _REFUSED.values(), ids=_REFUSED.keys())
def test_a_recursive_read_in_any_substitution_is_refused(project: Path, command: str) -> None:
    decision, said = _said(command, project)
    assert decision is Decision.DENY, said
