"""Script text a command writes into a shell is judged exactly as written, or denied.

``echo``/``printf`` piped into a shell, a here-string, a ``-c`` body and a
``source <( )`` of either hand the shell text the command itself carries. That
text is rebuilt exactly (one line per ``printf '%s\\n'`` argument, a comment
hiding only its own line) and judged as a script; a format, flag, escape or
quoting the guard does not decode exactly is denied when a shell runs it.
Synthetic fixtures only (see ``test_secret_file_guard_certain_roots``).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _CD,
    _judge,
    project,
)

from claude_code_hooks_daemon.core import Decision

_ = project

#: Written script text that reaches the protected entry under ``x/sub``.
WRITTEN_READERS = [
    "printf '%s\\n' '" + _CD + " x' 'grep -R foo sub' | bash",
    "printf '%s\\n' '# note' 'grep -R foo x' | bash",
    "printf '%s\\n' 'ls' 'grep -R foo x' | sh",
    "printf 'ls\\ngrep -R foo x\\n' | bash",
    "echo 'grep -R foo x' | bash",
    "echo -n 'grep -R foo x' | bash",
    "cat <<< 'grep -R foo x' | bash",
    "bash /dev/stdin <<< 'grep -R foo x'",
    "source <(echo grep -R foo x)",
    ". <(printf 'grep -R foo x\\n')",
    "bash <(echo grep -R foo x)",
    "source <(echo " + _CD + " x); grep -R foo sub",
    "bash <<< $'grep -R foo \\x78'",
    "bash -c $'grep -R foo \\170'",
    "bash -c $'ls\\ngrep -R foo x'",
]

#: A format, flag, escape or quoting that is not decoded exactly, run by a shell.
INEXACT_SCRIPTS = [
    "printf 'grep -R foo x\\012' | bash",
    "printf 'grep -R foo \\x78\\n' | bash",
    "printf '%b\\n' 'grep -R foo x' | bash",
    "printf '%s' 'grep -R foo x' | bash",
    "printf 'a %s\\n' 'b' | bash",
    "printf -- '%s\\n' 'ls' | bash",
    "echo -e 'ls\\ngrep -R foo x' | bash",
    "echo 'ls\\ngrep -R foo x' | bash",
    "echo $'ls\\ngrep -R foo x' | bash",
    "bash -c $'grep -R foo \\u0078'",
    "bash -c $'grep -R foo \\cx'",
    "bash -c $'grep -R foo \\xff'",
    'bash -c $"grep -R foo x"',
    "cat <<< $'grep -R foo x' | bash",
    "source <(echo -e 'grep -R foo x')",
]

#: Written script text that reads nothing protected, written in each modelled way.
EVERYDAY_WRITTEN = [
    "echo 'ls' | bash",
    "echo -n ls | bash",
    "printf 'make test\\n' | sh",
    "printf '%s\\n' 'ls' 'pwd' | bash",
    "printf '%s\\n' '# note' 'grep -R foo src' | bash",
    "cat <<< 'ls' | bash",
    "bash <<< 'grep -R foo src'",
    "bash /dev/stdin <<< 'ls'",
    "source <(echo ls)",
    "bash -c 'grep -R foo src'",
    "diff <(sort a) <(sort b)",
    "bash <<< $'echo \\x7ba,b\\x7d'",
    "bash -c $'ls\\npwd'",
    "bash -c $'grep -R foo src\\n'",
]


@pytest.mark.parametrize("command", WRITTEN_READERS)
def test_written_script_text_that_reads_a_protected_tree_is_denied(
    project: Path, command: str
) -> None:
    assert _judge(command, project)[0] == Decision.DENY


@pytest.mark.parametrize("command", INEXACT_SCRIPTS)
def test_script_text_not_decoded_exactly_is_denied_when_a_shell_runs_it(
    project: Path, command: str
) -> None:
    assert _judge(command, project)[0] == Decision.DENY


@pytest.mark.parametrize("command", EVERYDAY_WRITTEN)
def test_everyday_written_scripts_stay_allowed(project: Path, command: str) -> None:
    assert _judge(command, project)[0] == Decision.ALLOW
