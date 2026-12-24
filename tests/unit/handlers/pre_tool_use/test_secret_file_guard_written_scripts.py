"""Script text a command writes into a shell is judged exactly as written, or warned about.

``echo``/``printf`` piped into a shell, a here-string, a ``-c`` body and a
``source <( )`` of either hand the shell text the command itself carries. That
text is rebuilt exactly (one line per ``printf '%s\\n'`` argument, a comment
hiding only its own line) and judged as a script; a format, flag, escape or
quoting the guard does not decode exactly is a doubt when a shell runs it.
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
    "bash <<< $'grep -R foo \\x78'",
    "bash -c $'grep -R foo \\170'",
    'bash -c $"grep -R foo x"',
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


#: Written text holding a `$` or backtick the OUTER shell keeps literal (single quotes).
LITERAL_DOLLAR_READERS = [
    "echo 'echo $HOME; grep -R foo x' | bash",
    "printf '%s\\n' 'echo \"$HOME\"' 'grep -R foo x' | bash",
    "printf 'echo $HOME\\ngrep -R foo x\\n' | bash",
    "cat <<< 'echo $HOME; grep -R foo x' | bash",
    "source <(echo 'echo $HOME; grep -R foo x')",
    "source <(printf '%s\\n' 'echo $HOME' 'grep -R foo x')",
    "echo 'grep -R foo x # `' | bash",
    "bash <<< 'echo $HOME; grep -R foo x'",
]

#: Written text the OUTER shell expands before a shell reads it: not known.
EXPANDED_WRITTEN_TEXT = [
    'echo "$X" | bash',
    "echo $X | bash",
    'echo "a ${X}" | sh',
    "echo `id` | bash",
    "printf '%s\\n' \"$X\" | bash",
    'cat <<< "$X" | bash',
    'bash <<< "$X"',
    "bash <<< $X",
    'source <(echo "$X")',
    'bash <(printf "%s\\n" "$X")',
    "echo \\$X | bash",
]

#: Written text whose single-quoted `$` reads nothing protected.
LITERAL_DOLLAR_EVERYDAY = [
    "echo 'echo $HOME' | bash",
    "printf '%s\\n' 'echo $HOME' | bash",
    "cat <<< 'echo $HOME' | bash",
    "source <(echo 'echo $HOME')",
    "bash <<< 'echo $HOME'",
    'echo "it\'s" | bash',
]

#: ANSI-C bodies holding an escaped quote, and eval of ANSI-C text: decoded, then judged.
ANSI_C_ESCAPED_QUOTE_READERS = [
    "bash -c $'echo \\'it\\'\\ngrep -R foo x'",
    "bash <<< $'grep -R foo \\'x\\''",
    "bash -c $'grep -R foo \\'x\\''",
    "bash -c $'echo \\'a\\'; grep -R foo x'",
    "bash -c $'grep -R foo \\'x\\'' && echo done",
    "eval $'grep -R foo x'",
    "eval $'grep -R foo \\x78'",
    "eval $'ls\\ngrep -R foo x'",
]

#: A here-string attached to its operator is read as the spaced form is: decoded, judged.
ATTACHED_HERE_STRING_READERS = [
    "bash <<<$'grep -R foo x'",
    "bash <<<$'# a\\ngrep -R foo x'",
    "sh <<<$'grep -R foo x'",
    "bash -s <<<$'grep -R foo x'",
    "bash <<<'ls'$'\\n''grep -R foo x'",
    "bash <<< 'ls'$'\\n''grep -R foo x'",
    "bash <<<$'grep -R foo \\x78'",
    "bash >/dev/null <<<$'grep -R foo x'",
    "bash <<<$'ls' 2>/dev/null <<<$'grep -R foo x'",
]

#: The same attached spellings handing a shell a script that reads nothing protected.
ATTACHED_HERE_STRING_EVERYDAY = [
    "bash <<<$'make test'",
    "bash <<<'make test'",
    "bash <<<$'ls\\npwd'",
]

#: What a group or a list writes into a shell, and a move a sourced text makes: not followed.
GROUP_WRITTEN_TEXT = [
    "{ echo 'grep -R foo x'; } | bash",
    "{ echo ls; echo 'grep -R foo x'; } | bash",
    "{ printf '%s\\n' 'grep -R foo x'; } | sh",
    "(echo ls; echo 'grep -R foo x') | bash",
    "if true; then echo 'grep -R foo x'; fi | bash",
    "source <(echo " + _CD + " x); grep -R foo sub",
]

#: ANSI-C text that cannot be decoded exactly, run by a shell or eval.
ANSI_C_UNDECODABLE = [
    "eval $'grep -R foo \\u0078'",
    "bash <<<$'grep -R foo \\u0078'",
    "bash -c $'echo it\\'s \\u00e9\\ngrep -R foo x'",
]

#: ANSI-C bodies with an escaped quote that read nothing protected.
ANSI_C_EVERYDAY = [
    "bash -c $'echo it\\'s ok'",
    "eval $'ls\\npwd'",
    "bash <<< $'echo \\'a\\''",
]

#: A backslash-newline inside single quotes (or a quoted heredoc body) is kept, as bash
#: keeps it: the inner shell ends a comment at that newline and runs the next line.
QUOTED_CONTINUATION_READERS = [
    "bash -c '# note \\\ngrep -R foo x'",
    "bash -c 'ls # note \\\ngrep -R foo x'",
    "bash <<< '# note \\\ngrep -R foo x'",
    "bash <<'EOF'\n# note \\\ngrep -R foo x\nEOF",
    "bash <<'EOF'\nls # note \\\ngrep -R foo x\nEOF",
    "cat <<'EOF' | bash\n# note \\\ngrep -R foo x\nEOF",
    "printf '%s\\n' '# note \\' 'grep -R foo x' | bash",
]

#: The same shapes where bash joins the lines, or the joined text reads nothing.
QUOTED_CONTINUATION_EVERYDAY = [
    "bash -c 'echo a \\\nb'",
    "bash -c '# note \\\nls'",
    "bash <<EOF\n# note \\\ngrep -R foo x\nEOF",
    "bash <<'EOF'\nmake \\\n  test\nEOF",
    "bash <<'EOF'\necho 'a \\\nb'\nmake test\nEOF",
    "cat <<'EOF' | bash\nmake \\\n  test\nEOF",
]


def _fed(head: str, body: str, opener: str = "<<'EOF'", closer: str = "EOF") -> str:
    """``head`` fed a quoted heredoc ``body``, run from the fixture's ``c`` directory."""
    return f"{_FROM_C}{head} {opener}\n{body}\n{closer}"


_CONTINUED_READ = "grep -R foo \\\n../x"

#: A quoted heredoc body a shell runs: the body's bytes are kept as written, and the
#: shell running it joins a backslash-newline outside the body's own single quotes, so
#: the read root on the continued line is part of the read.
FED_BODY_CONTINUATION_READERS = [
    _fed("bash", _CONTINUED_READ),
    _fed("cat", _CONTINUED_READ).replace("cat <<'EOF'", "cat <<'EOF' | sh"),
    _fed("cat", _CONTINUED_READ).replace("cat <<'EOF'", "cat <<'EOF' | bash"),
    _fed("sou" + "rce " + "/".join(["", "dev", "stdin"]), _CONTINUED_READ),
    _fed("bash -s", "\t" + _CONTINUED_READ, "<<-'EOF'", "\tEOF"),
    _fed(". " + "/".join(["", "dev", "stdin"]), _CONTINUED_READ),
    _fed("bash", _CD + " \\\n..; grep -R foo x"),
    _fed("bash", _CD + " .. \\\n&& grep -R foo x"),
    _fed("bash", 'echo "a \\\nb"; ' + _CONTINUED_READ),
    _fed("bash", "echo 'a \\\n' && " + _CONTINUED_READ),
]

_STDIN = "/".join(["", "dev", "stdin"])
_FD0 = "/".join(["", "dev", "fd", "0"])
_SRC = "sou" + "rce"

#: Other ways a literal producer hands a shell its script.
SHELL_FEEDING_SHAPES = [
    f"printf '%s\\n' 'grep -R foo x' | {_SRC} {_STDIN}",
    f"printf '%s\\n' 'grep -R foo x' | . {_STDIN}",
    f"echo 'grep -R foo x' | {_SRC} {_FD0}",
    f"echo 'grep -R foo x' | bash {_FD0}",
    f"{_SRC} {_STDIN} <<< 'grep -R foo x'",
    f". {_STDIN} <<< 'grep -R foo x'",
    f"cat <<< 'grep -R foo x' | {_SRC} {_STDIN}",
    f"builtin {_SRC} <(echo grep -R foo x)",
    f"command {_SRC} <(echo grep -R foo x)",
    "builtin . <(echo grep -R foo x)",
    "sudo bash <(echo grep -R foo x)",
    "env bash <(echo grep -R foo x)",
    "timeout 5 bash <(echo grep -R foo x)",
    "nice bash <(echo grep -R foo x)",
    "setsid bash <(echo grep -R foo x)",
    f"if true; then {_SRC} <(echo grep -R foo x); fi",
    "while true; do bash <(echo grep -R foo x); done",
    f"{{ {_SRC} <(echo grep -R foo x); }}",
    "echo 'grep -R foo x' |& bash",
    "echo 'grep -R foo x' |& sh",
    f"{_SRC} <((echo grep -R foo x))",
    "bash < <(echo grep -R foo x)",
    f"{_SRC} {_STDIN} < <(echo grep -R foo x)",
    "echo 'grep -R foo x' | setsid bash",
    "echo 'grep -R foo x' | sudo bash",
    "echo 'grep -R foo x' | tee /dev/null | bash",
    "echo 'grep -R foo x' | cat | bash",
    "echo 'grep -R foo x' | bash -c 'bash'",
    f"echo 'grep -R foo x' | bash -c '{_SRC} {_STDIN}'",
    "echo 'grep -R foo x' | sh -c 'exec sh'",
    "echo 'grep -R foo x' | bash -c 'cat | bash'",
    'echo grep -R foo x | bash -c "$(cat)"',
]

#: The same shapes handing a shell a script that reads nothing protected.
SHELL_FEEDING_EVERYDAY = [
    f"printf '%s\\n' 'ls' | {_SRC} {_STDIN}",
    f"{_SRC} {_STDIN} <<< 'ls'",
    f"builtin {_SRC} <(echo ls)",
    "sudo bash <(echo ls)",
    f"if true; then {_SRC} <(echo ls); fi",
    "echo ls |& bash",
    "echo ls | cat | bash",
    "echo ls | bash -c 'bash'",
    "(echo ls) | bash",
]


@pytest.mark.parametrize(
    "command",
    LITERAL_DOLLAR_READERS
    + ANSI_C_ESCAPED_QUOTE_READERS
    + ATTACHED_HERE_STRING_READERS
    + QUOTED_CONTINUATION_READERS
    + FED_BODY_CONTINUATION_READERS
    + SHELL_FEEDING_SHAPES,
)
def test_script_text_handed_to_a_shell_is_judged(project: Path, command: str) -> None:
    assert _judge(command, project)[0] == Decision.DENY


@pytest.mark.parametrize("command", EXPANDED_WRITTEN_TEXT + GROUP_WRITTEN_TEXT + ANSI_C_UNDECODABLE)
def test_script_text_the_guard_does_not_know_warns(project: Path, command: str) -> None:
    _warning(command, project)


@pytest.mark.parametrize(
    "command",
    LITERAL_DOLLAR_EVERYDAY
    + ANSI_C_EVERYDAY
    + ATTACHED_HERE_STRING_EVERYDAY
    + QUOTED_CONTINUATION_EVERYDAY
    + SHELL_FEEDING_EVERYDAY,
)
def test_script_text_handed_to_a_shell_that_reads_nothing_protected_is_allowed(
    project: Path, command: str
) -> None:
    assert _judge(command, project)[0] == Decision.ALLOW


@pytest.mark.parametrize("command", WRITTEN_READERS)
def test_written_script_text_that_reads_a_protected_tree_is_denied(
    project: Path, command: str
) -> None:
    assert _judge(command, project)[0] == Decision.DENY


@pytest.mark.parametrize("command", INEXACT_SCRIPTS)
def test_script_text_not_decoded_exactly_warns_when_a_shell_runs_it(
    project: Path, command: str
) -> None:
    _warning(command, project)


@pytest.mark.parametrize("command", EVERYDAY_WRITTEN)
def test_everyday_written_scripts_stay_allowed(project: Path, command: str) -> None:
    assert _judge(command, project)[0] == Decision.ALLOW
