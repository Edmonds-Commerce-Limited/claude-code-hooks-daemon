"""Where the output of a command inside groups, loops and functions goes (GitHub #1129)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.printed_output import PrintedOutput
from claude_code_hooks_daemon.utils.secret_file_matching import substitution_inner_spans

FILTERS = frozenset({"grep", "head"})

#: The output of ``echo @`` is handed to another command.
HANDED_ON = {
    "group": "{ echo @; } | while read x; do cat $x; done",
    "group with a redirection": "{ echo @; } 2>&1 | xargs cat",
    "group in a group": "{ { echo @; }; } | x",
    "group past a filter": "{ echo @; } | grep a | x",
    "pipe before a line end": "{ echo @; } |\n x",
    "subshell": "( echo @ ) | x",
    "for loop": "for a in b; do echo @; done | x",
    "while loop": "while y; do echo @; done | x",
    "branch": "if y; then z; else echo @; fi | x",
    "arm of a case": "case a in\n(b) z ;;\nc|d) echo @ ;;\nesac | x",
    "function in a substitution": "f() { echo @; }; x $(f)",
    "function in quotes": 'f() { echo @; }; x "$(f)"',
    "function in a process substitution": "f() { echo @; }; x < <(f a)",
    "function piped on": "f() { echo @; }; f | x",
    "function in a piped group": "f() { echo @; }; { f; } | x",
    "function with the keyword": "function f { echo @; }; f | x",
    "function with the keyword and marks": "function f() { echo @; }; f | x",
    "function over a loop": "f() for a in b; do echo @; done; f | x",
    "function in parentheses": "f() ( echo @ ); f | x",
    "function on the next line": "f()\n{\n  echo @\n}\nf | x",
    "function through another": "f() { echo @; }; g() { f; }; x $(g)",
    "function through a later one": "g() { f; }; f() { echo @; }; g | x",
    "coprocess": "coproc { echo @; }",
    "named coprocess": "coproc n { echo @; }",
    "end of a loop it does not see open": "echo @; done | x",
}

SHOWN = {
    "plain": "echo @",
    "group": "{ echo @; }",
    "group into a filter": "{ echo @; } | grep a",
    "group and then": "{ echo @; } || x",
    "branch": "if x; then echo @; fi",
    "loop beside a piped one": "for a in b; do echo @; done; for a in b; do z; done | x",
    "after a piped group": "{ z; } | x; echo @",
    "before a piped group": "echo @; { z; } | x",
    "function called": "f() { echo @; }; f",
    "function called beside a pipe": "f() { echo @; }; f a; y | x",
    "function never called": "f() { echo @; }",
    "function beside one in a substitution": "f() { echo @; }; g() { z; }; f $(g)",
    "function into a filter": "f() { echo @; }; f | head",
    "defined in a piped group": "{ f() { echo @; }; } | x; f",
    "word like an end": "{ z done; echo @; }",
    "descriptor": "{ echo @ >&2; }",
    "calls itself": "f() { echo @; f; }; f",
}


def _reused(text: str) -> bool:
    output = PrintedOutput(text, substitution_inner_spans(text), FILTERS)
    return output.is_reused(text.index("@"))


@pytest.mark.parametrize("text", HANDED_ON.values(), ids=HANDED_ON.keys())
def test_output_that_another_command_gets(text: str) -> None:
    assert _reused(text)


@pytest.mark.parametrize("text", SHOWN.values(), ids=SHOWN.keys())
def test_output_that_is_only_shown(text: str) -> None:
    assert not _reused(text)


@pytest.mark.parametrize(
    "text",
    [
        "{ " * 30_000 + "echo @" + "; }" * 30_000 + " | x",
        "echo @; " + "y | " * 60_000 + "x",
        "".join(f"f{n}() {{ f{n + 1}; }}; " for n in range(15_000)) + "echo @; f0 | x",
    ],
    ids=["nested groups", "long pipe", "chain of functions"],
)
def test_a_long_text_costs_little(text: str) -> None:
    started = time.monotonic()
    _reused(text)
    assert time.monotonic() - started < 10
