"""A script that writes a program with a ``case`` in it is judged by what that program reads.

The here-document has no quotes around its end word, so ``\\$1`` in it is ``$1`` to the program
that is written (GitHub #1190).
"""

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_comment_star_1163 import (
    _is_denied,
    _write,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_comment_star_1163 import (
    project as project,
)

_CASE = 'case "\\$1" in\n  a) echo "\\$*";;\n  *) exit 1;;\nesac\n'


def _stub(body: str, opener: str = 'cat >"$d/stub" <<EOF') -> str:
    return f"{opener}\n{body}EOF\n"


_COMPARED = {
    "a case": _stub(_CASE),
    "a case of a program with its own shell": _stub(f"#!/bin/sh\n{_CASE}"),
    "a case without quotes": _stub("case \\$1 in *) exit 1;; esac\n"),
    "a case of a word with a parameter in it": _stub("case x\\$1 in *) exit 1;; esac\n"),
    "a test": _stub("[[ \\$1 == * ]] && exit 1\n"),
    "with a value of the script": _stub('case "$mode" in *) exit 1;; esac\n'),
    "in a function": f"mk() {{\n{_stub(_CASE)}}}\nmk\n",
    "two of them": _stub(_CASE) + _stub(_CASE),
    "with tabs in front": _stub(f"\t{_CASE}\t", 'cat >"$d/stub" <<-EOF'),
}
_READ = {
    "a read beside the case": _stub(f"{_CASE}cat *\n"),
    "a read in an arm": _stub("case a in *) cat *;; esac\n"),
    "a read in a substitution": _stub("case \\$(cat *) in *) exit 1;; esac\n"),
    "a read the script runs itself": _stub("case $(cat *) in *) exit 1;; esac\n"),
    "a case that is an argument": _stub("cat case x in *\n"),
    "a text joined with other words": f'eval cat "$({_stub("case a in *) x;; esac" + chr(10))})"\n',
}


@pytest.mark.parametrize("text", _COMPARED.values(), ids=_COMPARED.keys())
def test_a_pattern_the_written_program_compares_is_allowed(project: Path, text: str) -> None:
    assert not _write(project, text)
    assert not _is_denied(project, "Bash", {"command": text})


@pytest.mark.parametrize("text", _READ.values(), ids=_READ.keys())
def test_what_the_written_program_reads_is_refused(project: Path, text: str) -> None:
    assert _write(project, text)
