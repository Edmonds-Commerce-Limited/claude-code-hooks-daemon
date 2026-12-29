"""A backslash in a parameter expansion takes the character behind it as text.

Bash looks for the closing brace of ``${name/pattern/text}`` past an escaped character, in
double quotes and outside of them. Each row is read beside bash itself: a brace group on the
same word is expanded only where the expansion ends as the reader says. The operators are a
closed list; behind any other the reader gives up.

The first group of rows runs the bash of the machine the tests run on. Where there is none it
is skipped and says so.
"""

from __future__ import annotations

import shutil
import subprocess

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils import shell_expansion
from claude_code_hooks_daemon.utils.shell_expansion import (
    UnresolvableBraceQuotingError,
    iter_shell_brace_words,
)

_BASH = shutil.which("bash")
#: What stands before the escaped character and behind it, for each operator of the list.
_OPERATORS = [
    ("a/", "/x"),
    ("a//", "/x"),
    ("a/q/", ""),
    ("a//q/", ""),
    ("a#", ""),
    ("a##", ""),
    ("a%", ""),
    ("a%%", ""),
    ("1/", "/x"),
]
_ESCAPED = ["}", "{", "'", '"', "$", "`", "/", "\\"]
_BODIES = [
    f"{before}\\{character}{behind}" for before, behind in _OPERATORS for character in _ESCAPED
]
EXPANSIONS = [f'"${{{body}}}"' for body in _BODIES] + [f"${{{body}}}" for body in _BODIES]
#: An escaped closing brace behind what is not on the list.
_OTHER_BODIES = [
    r"a^\}",
    r"a^^\}",
    r"a,\}",
    r"a,,\}",
    r"a@\}",
    r"a:\}",
    r"a:1:\}",
    r"a[\}]",
    r"a[0]/\}/x",
    r"a[@]/\}/x",
    r"!a/\}/x",
    r"!a\}",
    r"#a\}",
    r"#\}",
    r"@/\}/x",
    r"*/\}/x",
    r"?/\}/x",
    r"a\}",
]
OTHERS = [f'"${{{body}}}"' for body in _OTHER_BODIES] + [f"${{{body}}}" for body in _OTHER_BODIES]
NOT_READ = [
    "\"${a/'\\{'/x}\"",
    '"${a/\\/{/x}"',
    "\"${a/\\\\'{'/x}\"",
    '"${a/\\/x',
    "${a/\\",
]


@pytest.mark.skipif(_BASH is None, reason="no bash on this machine to compare with")
@pytest.mark.parametrize("expansion", EXPANSIONS)
def test_bash_ends_the_expansion_where_the_reader_does(expansion: str) -> None:
    printed = subprocess.run(
        [_BASH or "bash", "-fc", f"a=p\nprintf '%s\\n' {expansion}.qq-{{a,b}}", "bash", "p"],
        capture_output=True,
        text=True,
        check=True,
        timeout=Timeout.QA_TEST_TIMEOUT,
    ).stdout.splitlines()
    # No pattern fits the value, so anything but the value itself is text of the expansion.
    assert printed == ["p.qq-a", "p.qq-b"]
    word = f"{expansion}.qq-{{a,b}}"
    end = shell_expansion._parameter_end(
        word, word.index("$"), None, in_double=expansion.startswith('"')
    )
    assert end == expansion.rindex("}") + 1
    assert word in list(iter_shell_brace_words(f"cat {word}"))


@pytest.mark.parametrize("expansion", EXPANSIONS)
def test_a_group_further_down_is_reported(expansion: str) -> None:
    assert ".qq-{a,b}" in list(iter_shell_brace_words(f"r={expansion}\ncat .qq-{{a,b}}"))


@pytest.mark.parametrize("expansion", OTHERS)
def test_behind_any_other_operator_it_is_still_not_read(expansion: str) -> None:
    with pytest.raises(UnresolvableBraceQuotingError):
        list(iter_shell_brace_words(f"r={expansion}\ncat .qq-{{a,b}}"))


@pytest.mark.parametrize("expansion", NOT_READ)
def test_what_is_not_certain_is_still_not_read(expansion: str) -> None:
    with pytest.raises(UnresolvableBraceQuotingError):
        list(iter_shell_brace_words(f"r={expansion}\ncat .qq-{{a,b}}"))
