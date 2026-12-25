"""Where the output of a command inside groups, loops and functions goes (GitHub #1129)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.printed_output import PrintedOutput
from claude_code_hooks_daemon.utils.shell_segmentation import (
    UnplaceableSubstitutionError,
    substitution_inner_spans,
)
from tests.load_scaling import scaled_seconds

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
    "function called in quotes": 'f() { echo @; }; "f" | x',
    "function called in quotes with an empty word": 'f() { echo @; }; "f"""  | x',
    "function called with a backslash": "f() { echo @; }; \\f | x",
    "function called by a variable": "f() { echo @; }; F=f; $F | x",
    "function called by a variable in a substitution": "f() { echo @; }; F=f; x $($F)",
    "function called in quotes in a substitution": "f() { echo @; }; x $(y; 'f')",
    "function called after an assignment": "f() { echo @; }; a=b 'f' | x",
    "function called after a redirection": "f() { echo @; }; 2>&1 'f' | x",
    "function called in a piped group": "f() { echo @; }; { y; 'f'; } | x",
    "function called in quotes through another": "f() { echo @; }; g() { 'f'; }; g | x",
    "function in an eval": "f() { echo @; }; eval 'f' | x",
    "function in a shell given by its path": "f() { echo @; }; f; /bin/sh -c 'f' | x",
    "function in a trap": "f() { echo @; }; x $(trap 'f' EXIT)",
    "exported function": "f() { echo @; }; export -f f; bash -c 'f' | x",
    "function exported by an option": "set -a; f() { echo @; }; ./y | x",
    "function exported by a later option": "set -e -a; f() { echo @; }; env y | x",
    "function exported by options in one word": "f() { echo @; }; set -eua; ./y | x",
    "function exported on the next line": "f() { echo @; }; set -e\\\n -a; ./y | x",
    "function exported after a word": "f() { echo @; }; set -o pipefail -a; ./y | x",
    "function exported by a second set": "f() { echo @; }; set -e; set -a; ./y | x",
    "function exported by a declaration": "f() { echo @; }; declare -fx f; ./y | x",
    "brace in a comment": "f() { # ; }\n:; echo @\n}; x $(f)",
    "quote in a comment": "f() { # don't\n:; echo @\n}; x $(f)",
    "quote in a comment of a group": "{ # don't\necho @\n} | x",
    "brace in a default value": "f() { : ${y:-a;}; echo @; }; x $(f)",
    "brace in a nested default value": "f() { : ${y:-${z:-;};}; echo @; }; x $(f)",
    "brace in a here-document": "f() { y <<E\n}\nE\necho @; }; x $(f)",
    "braces in a here-document": "f() { y <<E\n}\n{\nE\necho @; }; x $(f)",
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
    "beside a call in quotes": "f() { echo @; }; f; 'y' a",
    "beside a piped plain command": "f() { echo @; }; f; a=b y 'c' | x",
    "beside a piped path": "f() { echo @; }; f; /usr/bin/y 'c' | x",
    "beside a comment": "f() { echo @; } # a }\nf",
    "length of a variable": "f() { echo @; y ${#a} $#; }; f",
    "options that export nothing": "f() { echo @; }; f; set -e -o pipefail",
    "an option of the next command": "f() { echo @; }; f; set -e; ls -a",
    "a word that ends like set": "f() { echo @; }; f; reset -a",
    "quote in a comment and no group": "echo @ # don't",
}


def _reused(text: str) -> bool:
    return PrintedOutput(text, _regions(text), FILTERS).is_reused(text.index("@"))


def _regions(text: str) -> list[tuple[int, int]] | None:
    try:
        return substitution_inner_spans(text)
    except UnplaceableSubstitutionError:
        return None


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
        "".join(f"f{n}() {{ 'y'; }}; " for n in range(15_000)) + "echo @; f0 | x",
        "f() { echo @; }; " + "${a:-" * 40_000,
        "f() { echo @; }; x $(" + "a=b " * 40_000 + "y)",
        "f() { echo @; }; " + "export " * 40_000,
        "f() { echo @; }; " + "set " * 40_000,
        "f() { echo @; }; set" + "\tx" * 40_000,
        "f() { echo @; }; set " + "!x " * 40_000,
        "f() { echo @; }; set " + "-set " * 40_000,
    ],
    ids=[
        "nested groups",
        "long pipe",
        "chain of functions",
        "functions with quoted calls",
        "nested default values",
        "many assignments",
        "many exports",
        "many sets",
        "many options after tabs",
        "many options",
        "many options that end in set",
    ],
)
def test_a_long_text_costs_little(text: str) -> None:
    started = time.monotonic()
    _reused(text)
    assert time.monotonic() - started < scaled_seconds(10)
