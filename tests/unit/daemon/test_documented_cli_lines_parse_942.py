"""Every ``hooks-daemon`` command line in RELEASING.md is one the CLI takes (GitHub #942).

The document asked for an option the verb does not have, and the release stopped on it.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon.cli import build_parser

_DOCUMENT = Path(__file__).resolve().parents[3] / "CLAUDE" / "development" / "RELEASING.md"
_CALL = re.compile(r"(?:^|[\s`(\"])(?:\.?/?[\w.-]+/)*bin/hooks-daemon (?P<rest>[a-z][^\n]*)")
_PLACEHOLDER = re.compile(r"<[a-z][^<>]*>")
_ENDS = {"&&", "||", "|", ";", ">", ">>", ")", "&"}


def _words(rest: str) -> list[str]:
    """The arguments of a call, up to the sign, the comment or the code mark that ends it."""
    lexer = shlex.shlex(
        _PLACEHOLDER.sub("X", rest.split("`")[0]).split(')"')[0], posix=True, punctuation_chars=True
    )
    lexer.whitespace_split = True
    words: list[str] = []
    for word in lexer:
        if word in _ENDS:
            break
        words.append(word)
    return words


def _calls() -> list[list[str]]:
    return [_words(found["rest"]) for found in _CALL.finditer(_DOCUMENT.read_text("utf-8"))]


def test_the_document_holds_such_lines() -> None:
    assert ["active-wip", "clear", "release/X.Y.Z"] in _calls()
    assert ["scratch", "new", "rc-upgrade", "--ttl", "60m"] in _calls()


@pytest.mark.parametrize("words", _calls(), ids=" ".join)
def test_the_cli_takes_the_line(words: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    try:
        build_parser().parse_args(words)
    except SystemExit as exc:
        said = capsys.readouterr().err
        # A verb alone may only be named in a sentence: it has to exist, no more.
        if len(words) > 1 or "arguments are required" not in said:
            pytest.fail(f"exit {exc.code}: {said}")


def test_a_wrong_option_is_noticed() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(_words('active-wip add b --seat s --reason "x"'))
