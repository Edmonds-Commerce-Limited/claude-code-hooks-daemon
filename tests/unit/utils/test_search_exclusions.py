"""The word that says what a search leaves out names nothing the search reads (GitHub #842)."""

import time

import pytest

from claude_code_hooks_daemon.utils.search_exclusions import without_search_exclusions
from tests.load_scaling import scaled_seconds

_MASKED = {
    "grep, attached": ("grep -rn a sub --exclude='*.k'", "grep -rn a sub --exclude=xxxxx"),
    "grep, unquoted": ("grep -rn a sub --exclude=*.k", "grep -rn a sub --exclude=xxx"),
    "grep, a folder": ("grep -rn a sub --exclude-dir=kk", "grep -rn a sub --exclude-dir=xx"),
    "grep behind a pipe": ("ls | grep a --exclude=k.k", "ls | grep a --exclude=xxx"),
    "rg, attached": ("rg a sub --glob='!*.k'", "rg a sub --glob=xxxxxx"),
    "rg, two words": ("rg a sub -g '!*.k'", "rg a sub -g xxxxxx"),
    "rg, glued": ("rg a sub -g'!*.k'", "rg a sub -gxxxxxx"),
    "git, a pathspec": ("git grep a -- sub ':!*.k'", "git grep a -- sub xxxxxxx"),
    "git, the caret": ("git diff -- sub ':^*.k'", "git diff -- sub xxxxxxx"),
    "git, the long form": (
        "git -C r log -- ':(exclude)*.k'",
        "git -C r log -- xxxxxxxxxxxxxxx",
    ),
    "find, not": ("find sub -not -name '*.k' -print", "find sub -not -name xxxxx -print"),
    "find, an exclamation mark": (
        "find sub ! -iname '*.k' -exec cat {} +",
        "find sub ! -iname xxxxx -exec cat {} +",
    ),
    "find, prune": (
        "find sub -name '*.k' -prune -o -print",
        "find sub -name xxxxx -prune -o -print",
    ),
    "two in one command": (
        "grep a --exclude=k.k b && rg a -g '!k.k'",
        "grep a --exclude=xxx b && rg a -g xxxxxx",
    ),
}

_KEPT = {
    "grep, an inclusion": "grep -rn a sub --include='*.k'",
    "grep, a list read from a file": "grep -rn a sub --exclude-from=k.k",
    "grep, a file beside it": "grep -n a k.k",
    "grep, the option is its pattern": "grep -e --exclude k.k",
    "grep, the option is an operand": "grep -- --exclude k.k",
    "find, words of the program it runs": "find sub -exec cat -not -name k.k {} +",
    "rg, a glob that adds": "rg a sub -g '*.k'",
    "another command": "cat --exclude=k.k",
    "find, a name": "find sub -name '*.k' -exec cat {} +",
    "find, not not": "find sub -not -not -name '*.k' -exec cat {} +",
    "find, a negated group": "find sub -not ( -not -name '*.k' ) -exec cat {} +",
    "find, not, then or": "find sub -not -name '*.k' -o -exec cat {} +",
    "find, not, then a comma": "find sub -not -name '*.k' , -exec cat {} +",
    "find, prune, then an action": "find sub -name '*.k' -prune -exec cat {} +",
    "find, not prune": "find sub -not -name '*.k' -prune -o -exec cat {} +",
    "a value the shell computes": 'grep a sub --exclude="$(cat k.k)"',
    "a variable": "grep a sub --exclude=$K",
    "the word used again": "grep a sub --exclude k.k; cat $_",
    "inside a quoted program": "ssh h \"grep a sub --exclude='*.k'\"",
}


@pytest.mark.parametrize(("command", "masked"), _MASKED.values(), ids=_MASKED.keys())
def test_an_exclusion_is_masked_in_place(command: str, masked: str) -> None:
    assert without_search_exclusions(command) == masked
    assert len(masked) == len(command)


@pytest.mark.parametrize("command", _KEPT.values(), ids=_KEPT.keys())
def test_what_may_read_the_file_is_kept(command: str) -> None:
    assert without_search_exclusions(command) == command


@pytest.mark.parametrize(
    "piece", ["grep --exclude=a ", "find -not -name a ", "rg -g '!a' | ", "git ':!a'; ", "'"]
)
def test_a_long_command_is_read_in_linear_time(piece: str) -> None:
    started = time.monotonic()
    without_search_exclusions("grep a; find b; rg c; git d; " + piece * 8_000)
    assert time.monotonic() - started < scaled_seconds(5)
