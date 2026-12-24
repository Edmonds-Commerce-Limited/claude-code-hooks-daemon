"""Script text a command substitution hands to eval or a -c shell.

Only command TEXT is judged. ``eval "$(X)"`` and ``bash -c "$(X)"`` run the
output of X: when X is another command, its output is not known and the
command keeps main's verdict (X itself is still judged as a command), as
``source <(X)`` does. When X writes literal text (``echo``/``printf`` of
literal words, ``cat <<<``), that text is judged as a -c body; text that
cannot be rebuilt exactly is allowed with a warning. A heredoc or here-string
inside the substitution is literal input any reader may pass on, and a plain
variable may hold anything, so both warn too.
Synthetic fixtures only (see ``test_secret_file_guard_certain_roots``).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import (
    _CD,
    _FROM_C,
    _judge,
    _warning,
    project,
)

from claude_code_hooks_daemon.core import Decision

_ = project

_READ = "grep -" + "R foo x"
_SAFE_READ = "grep -" + "R foo src"
_VAR = chr(36) + "v"
_SUB = chr(36) + chr(40)
_TICK = chr(96)
_DQ = chr(34)


def _quoted_sub(inner: str) -> str:
    return f"{_DQ}{_SUB}{inner}){_DQ}"


#: Another command's output handed to eval or a -c shell: main's verdict.
OTHER_COMMAND_OUTPUT = [
    f"eval {_quoted_sub('ssh-agent -s')}",
    f"eval {_quoted_sub('pip completion --bash')}",
    f"eval {_quoted_sub('direnv hook bash')}",
    f"eval {_quoted_sub('pyenv init -')}",
    f"eval {_quoted_sub('rbenv init -')}",
    f"eval {_quoted_sub('gh completion -s zsh')}",
    f"eval {_DQ}{_TICK}ssh-agent -s{_TICK}{_DQ}",
    f"FOO=1 eval {_quoted_sub('ssh-agent -s')}",
    f"bash -c {_quoted_sub('pyenv init -')}",
    f"sh -c {_quoted_sub('direnv hook bash')}",
    f"eval {_quoted_sub('ssh-agent -s')} && {_SAFE_READ}",
    f"eval {_quoted_sub('echo ' + chr(39) + 'make test' + chr(39))}",
    f"bash -c {_quoted_sub('printf ' + chr(39) + 'make test' + chr(39))}",
    f"bash -c {_quoted_sub('echo ls')} {chr(36)}'a'",
]

#: Literal text a substitution writes is judged.
SUBSTITUTED_SCRIPT_DENIED = [
    f"eval {_quoted_sub(chr(39).join(('echo ', _READ, '')))}",
    f"bash -c {_quoted_sub(chr(39).join(('printf ', _READ, '')))}",
    f"sh -c {_quoted_sub('echo ' + _READ)}",
    f"eval {_DQ}{_TICK}echo {_READ}{_TICK}{_DQ}",
    f"eval {_quoted_sub('cat <<<' + chr(39) + _READ + chr(39))}",
    f"eval {_quoted_sub(_READ)}",
    f"eval {_quoted_sub('ssh-agent -s')} && {_READ}",
    f"echo '{_READ}' | eval {_quoted_sub('cat')}",
    f"echo '{_READ}' | bash -c {_quoted_sub('cat')}",
]

#: Text the substitution writes in a way the guard does not rebuild: not known.
SUBSTITUTED_SCRIPT_NOT_KNOWN = [
    f"eval {_TICK}echo {_READ}{_TICK}",
    f"eval {_SUB}echo {_READ})",
    f"bash -c {_DQ}{_SUB}cat <<'EOF'\n{_READ}\nEOF\n){_DQ}",
    f"eval {_quoted_sub('echo ' + _VAR)}",
    f"eval {_quoted_sub('echo a; echo b')}",
    f"eval {_quoted_sub('echo ' + chr(39) + _READ + chr(39) + ' | cat')}",
    f"bash -c {_quoted_sub('ssh-agent -s')} {_READ}",
    f"{_FROM_C}eval {_quoted_sub(chr(39).join(('echo ', _CD + ' ..', '')))} && {_READ}",
]

#: A plain variable handed to eval or a -c shell: its text is not known.
VARIABLE_SCRIPT_NOT_KNOWN = [
    f"eval {_DQ}{_VAR}{_DQ}",
    f"eval {_VAR}",
    f"bash -c {_DQ}{_VAR}{_DQ}",
    f"eval {_DQ}{_SUB}ssh-agent -s); {_VAR}{_DQ}",
    f"eval {_DQ}{_SUB}ssh-agent -s) {_SUB}pyenv init -){_DQ}",
    # Unquoted: split and globbed, and its extent is a guess where a segment is unwrapped.
    f"eval {_SUB}ssh-agent -s)",
    f"eval {_TICK}ssh-agent -s{_TICK}",
    f"sh -c {_SUB}echo ls)",
]


#: Commands that pass on literal input they are given, but are not known text writers.
_PASSING_READERS = ["tr a a", "sort", "head -n 5", "tail -n 5", "tee", "grep -v zz", "uniq"]


def _heredoc_sub(reader: str, operator: str = "<<") -> str:
    return f"{_DQ}{_SUB}{reader} {operator}'Y'\n{_READ}\nY\n){_DQ}"


#: Literal script input inside the substitution, passed on by its reader: not known.
LITERAL_INPUT_PASSED_ON = [
    *(f"eval {_heredoc_sub(reader)}" for reader in _PASSING_READERS),
    *(f"bash -c {_heredoc_sub(reader)}" for reader in _PASSING_READERS),
    *(f"eval {_heredoc_sub(reader, '<<-')}" for reader in _PASSING_READERS),
    *(f"sh -c {_heredoc_sub(reader, '<<-')}" for reader in _PASSING_READERS),
    *(
        f"eval {_quoted_sub(reader + ' <<<' + chr(39) + _READ + chr(39))}"
        for reader in _PASSING_READERS
    ),
    *(
        f"bash -c {_quoted_sub(reader + ' <<< ' + chr(39) + _READ + chr(39))}"
        for reader in _PASSING_READERS
    ),
    f"eval {_DQ}{_TICK}sort <<<'{_READ}'{_TICK}{_DQ}",
    f"eval {_DQ}{_SUB}true; sort <<'Y'\n{_READ}\nY\n){_DQ}",
    f"bash -c {_DQ}{_SUB}sort <<<'{_READ}' | uniq){_DQ}",
]


@pytest.mark.parametrize("command", LITERAL_INPUT_PASSED_ON)
def test_literal_input_a_substituted_command_passes_on_warns(project: Path, command: str) -> None:
    _warning(command, project)


@pytest.mark.parametrize("command", SUBSTITUTED_SCRIPT_NOT_KNOWN + VARIABLE_SCRIPT_NOT_KNOWN)
def test_script_text_the_guard_does_not_know_warns(project: Path, command: str) -> None:
    _warning(command, project)


@pytest.mark.parametrize("command", OTHER_COMMAND_OUTPUT)
def test_other_command_output_keeps_mains_verdict(project: Path, command: str) -> None:
    assert _judge(command, project)[0] == Decision.ALLOW


@pytest.mark.parametrize("command", SUBSTITUTED_SCRIPT_DENIED)
def test_substituted_script_text_reading_a_protected_tree_is_denied(
    project: Path, command: str
) -> None:
    assert _judge(command, project)[0] == Decision.DENY
