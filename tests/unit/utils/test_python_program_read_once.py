"""Several checks of one command ask for the same Python program: it is read once."""

import logging
import tokenize

import pytest

from claude_code_hooks_daemon.utils import shell_expansion
from claude_code_hooks_daemon.utils.request_memo import request_memo_scope


def test_a_program_that_is_no_python_is_named_once(caplog: pytest.LogCaptureFixture) -> None:
    """Every check of the command would log the same line, and the log's places are few."""
    with caplog.at_level(logging.DEBUG), request_memo_scope():
        for _ in range(4):
            assert shell_expansion.python_program_streams("print 'read once' (") is None

    assert len(caplog.records) == 1


def test_a_readable_program_is_parsed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    read: list[str] = []
    tokens_of = shell_expansion._literal_tokens

    def counted(source: str, line_starts: list[int], tokens: list[tokenize.TokenInfo]) -> object:
        read.append(source)
        return tokens_of(source, line_starts, tokens)

    monkeypatch.setattr(shell_expansion, "_literal_tokens", counted)
    program = "x = 'read once {a,b}'"

    with request_memo_scope():
        found = [shell_expansion.python_program_streams(program) for _ in range(4)]

    assert read == [program]
    assert found[0] is not None
    assert "read once {a,b}" in found[0].literals
    assert all(streams == found[0] for streams in found)
