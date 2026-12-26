"""Python text nested past the parser's own stack is unreadable, not an error.

The parser answers some deep nesting with ``MemoryError`` rather than ``RecursionError``,
and any quoted text or here-document of a command may be parsed.
"""

import ast
import time

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use import (
    secret_file_guard,
    subagent_full_qa_blocker,
)
from claude_code_hooks_daemon.utils import python_text_globs, shell_expansion
from tests.load_scaling import scaled_seconds

_DEEP = "x = " + "-" * 6000 + "a * b"


def test_the_parser_answers_the_text_with_an_error_of_its_own() -> None:
    with pytest.raises((MemoryError, RecursionError)):
        ast.parse(_DEEP)


def test_every_reader_of_python_text_takes_it_as_unreadable() -> None:
    code = f"y = 'cat notes'\n{_DEEP}"
    assert shell_expansion.python_program_streams(code) is None
    assert secret_file_guard._parse_python_fragment(code) is None
    assert subagent_full_qa_blocker._python_strings_of(code, []).texts == ["cat notes"]
    assert subagent_full_qa_blocker._passed_literals(code) == (["cat notes"], [])
    assert subagent_full_qa_blocker._files_run_in_process(code) == []


def test_a_command_holding_such_a_text_has_no_evident_code() -> None:
    assert list(python_text_globs.evident_code_offsets(f"cat <<'E'\n{_DEEP}\nE")) == []


@pytest.mark.parametrize(
    ("command", "found"),
    [
        ("cat <<'E'\nx = a * b\nE\n", 1),
        ("cat <<-E\n\tE2\n\tE\nx = a * b\n", 0),
        ("cat <<A <<'B'\nx = a * b\nA\nx = c * d\nB\n", 1),
        ("out=$(cat <<E\nx = a * b\nE)", 1),
        ("cat <<E\nx = a * b\nEE\n", 0),
        ("cat <<E\nx = a * b\nEE\nE\ncat <<F\ny = a * b\nF", 2),
    ],
)
def test_a_here_document_ends_at_its_own_word(command: str, found: int) -> None:
    assert len(list(python_text_globs.evident_code_offsets(command))) == found


def test_many_openers_without_an_end_are_read_in_one_pass() -> None:
    command = "cat <<'E'\n" + 'out << name << " * ";\n' * 8000 + "E\n"
    started = time.monotonic()
    list(python_text_globs.evident_code_offsets(command))
    assert time.monotonic() - started < scaled_seconds(1.5)
