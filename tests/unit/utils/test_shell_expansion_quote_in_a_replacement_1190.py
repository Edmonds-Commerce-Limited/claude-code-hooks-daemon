"""A quote written ``$'…'`` in a parameter expansion is read as one text (GitHub #1190).

Bash 5.2 takes a brace in it as text, in double quotes and outside of them. The other quotes
in such an expansion, and a bare brace, are still not read with certainty.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.shell_expansion import (
    UnresolvableBraceQuotingError,
    iter_shell_brace_words,
)

READ = [
    "\"${a/$'f() {'/$'f() }'}\"",
    "${a/$'f() {'/$'f() }'}",
    "\"${a#$'}'}\"",
    "\"${a%$'\\'}'}\"",
    "\"${a//$'{p,q}'}\"",
    '"${a/\\{/x}"',
]
NOT_READ = ["\"${a/'{'/x}\"", '"${a/{/x}"']


@pytest.mark.parametrize("expansion", READ)
def test_a_group_behind_it_is_reported(expansion: str) -> None:
    words = list(iter_shell_brace_words(f"r={expansion}\ncat .p-{{a,b}}"))
    assert ".p-{a,b}" in words
    assert "{p,q}" not in words


@pytest.mark.parametrize("expansion", READ)
def test_a_group_on_the_same_word_is_reported(expansion: str) -> None:
    words = list(iter_shell_brace_words(f"cat {expansion}.p-{{a,b}}"))
    assert any(word.endswith(".p-{a,b}") for word in words)


@pytest.mark.parametrize("expansion", NOT_READ)
def test_what_is_not_certain_is_still_refused(expansion: str) -> None:
    with pytest.raises(UnresolvableBraceQuotingError):
        list(iter_shell_brace_words(f"r={expansion}\ncat .p-{{a,b}}"))
