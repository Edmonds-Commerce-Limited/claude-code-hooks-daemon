"""The raw-text reading of an unreadable ``gh`` command keeps a ``gh api`` call whole.

When the reader cannot follow a command, its text is read for anything that could carry a
ref delete, including a word whose value is unknown handed to ``gh api``. That reading
takes a ``gh api`` call up to the next pipe, list operator or newline. The ``&`` of a
redirect operator (``2>&1``, ``>&2``, ``<&0``, ``&>``, ``&>>``) and the ``|`` of ``>|`` are
part of that operator and end nothing, so a word after them is still an argument of
``gh``. ``$@`` and ``$*`` are expansions whose value is unknown, like ``$name``.

The #851 remainder: a backquote inside single quotes, or one escaped with a backslash, is
literal text, so a body that names a wrapper command in backquotes is no substitution.
"""

import pytest

from claude_code_hooks_daemon.core.gh_delete_routes import names_a_gh_delete

#: A word whose value is unknown reaches ``gh api`` past a redirect operator.
_UNKNOWN_WORD_AFTER_A_REDIRECT = [
    "M=$(cat f); gh api repos/O/R/x 2>&1 $M | cat",
    "M=$(cat f); gh api repos/O/R/x >&2 $M | cat",
    "M=$(cat f); gh api repos/O/R/x <&0 $M | cat",
    "M=$(cat f); gh api repos/O/R/x &>o.txt $M | cat",
    "M=$(cat f); gh api repos/O/R/x &>>o.txt $M | cat",
    "M=$(cat f); gh api repos/O/R/x >| o.txt $M | cat",
    "M=$(cat f); gh api repos/O/R/x 1>&2 2>&1 $M | cat",
]

#: A substitution reaches ``gh`` past a redirect operator.
_SUBSTITUTION_AFTER_A_REDIRECT = [
    "x=1; gh api repos/O/R/x 2>&1 $(cat a) | cat",
    "x=1; gh api repos/O/R/x &>o `cat a` | cat",
    "x=1; gh api repos/O/R/x >| o $(cat a) | cat",
]

#: The positional parameters as a whole, quoted or not.
_POSITIONAL_PARAMETERS = [
    "x=1; gh api $@ | cat",
    "x=1; gh api $* | cat",
    'x=1; gh api "$@" | cat',
    'x=1; gh api "${@}" | cat',
    'x=1; gh api "${a[@]}" | cat',
    'x=1; gh api "${@:2}" | cat',
    "x=1; gh api repos/O/R/x $@ | cat",
]


def test_a_double_quoted_star_is_one_word_and_stays_allowed() -> None:
    assert names_a_gh_delete('x=1; gh api "$*" | cat') is False


#: Read-only shapes the pipe or list operator really ends: nothing unknown reaches ``gh``.
_STILL_ALLOWED = [
    "x=1; gh api repos/O/R/x |& cat",
    "x=1; gh api repos/O/R/x 2>&1 | cat",
    "x=1; gh api repos/O/R/x &>o.txt | cat",
    "x=1; gh api repos/O/R/x & cat $M",
    "x=1; gh api repos/O/R/x && cat $M",
    "x=1; gh api repos/O/R/x || cat $M",
    "D=x && gh api repos/O/R/a &> $D/o.txt | cat",
]


@pytest.mark.parametrize("command", _UNKNOWN_WORD_AFTER_A_REDIRECT)
def test_an_unknown_word_after_a_redirect_operator_is_a_possible_delete(command: str) -> None:
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize("command", _SUBSTITUTION_AFTER_A_REDIRECT)
def test_a_substitution_after_a_redirect_operator_is_a_possible_delete(command: str) -> None:
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize("command", _POSITIONAL_PARAMETERS)
def test_the_positional_parameters_are_an_unknown_word(command: str) -> None:
    assert names_a_gh_delete(command) is True


@pytest.mark.parametrize("command", _STILL_ALLOWED)
def test_a_read_only_call_the_operator_really_ends_stays_allowed(command: str) -> None:
    assert names_a_gh_delete(command) is False


_BODY_FILE = "> b.md && gh issue create --title t --body-file b.md"


@pytest.mark.parametrize(
    "printf",
    [
        "printf '%s\\n' 'Use `xargs` to wrap'",
        "printf 'Use `xargs` to wrap'",
        'printf "Use \\`xargs\\` to wrap"',
        "printf Use\\ \\`xargs\\`",
        "printf 'Use `xargs` to wrap' 2>&1",
        "printf 'Use `xargs` to wrap' >&2",
    ],
)
def test_a_literal_backquote_in_a_body_is_no_substitution_851(printf: str) -> None:
    assert names_a_gh_delete(f"{printf} {_BODY_FILE} && rm b.md") is False


@pytest.mark.parametrize(
    "printf",
    [
        'printf "Use `xargs` to wrap"',
        "printf Use\\ `xargs`",
        "printf 'a'`xargs`",
        'printf "a\\\\`xargs`"',
    ],
)
def test_a_real_substitution_in_a_body_is_still_judged_851(printf: str) -> None:
    assert names_a_gh_delete(f"{printf} {_BODY_FILE}") is True
