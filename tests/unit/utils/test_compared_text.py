"""Which quoted text of a shell script is only compared, or can be no command (GitHub #737)."""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils import compared_text
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.compared_text import text_blanked

#: Stands for a protected name; the reader knows no names.
_NAME = "token_file"


def unrunnable_text_spans(command: str) -> list[tuple[int, int]]:
    return compared_text.unrunnable_text_spans(command, sfm._quoted_spans(command))


class TestTextThatIsOnlyCompared:
    @pytest.mark.parametrize(
        "script",
        [
            f"grep -q 'err.*{_NAME}' \"$out\"",
            f'grep -q "err.*{_NAME}" "$out"',
            f"grep -E '[(].*{_NAME} 1[)] failed$' \"$out\"",
            f"if ! grep -qF '{_NAME}' log.txt; then echo no; fi",
            f"/usr/bin/grep -c -e 'a.*{_NAME}' -e '{_NAME}b' log.txt",
            f"grep --regexp 'a.*{_NAME}' log.txt",
            f"cat log.txt | grep -q '.*{_NAME}' && echo hit",
            f"grep -q '.*{_NAME}' log.txt || exit 1",
            f"# don't stop\ngrep -q '.*{_NAME}' log.txt\n",
            f'[[ $out == *"{_NAME}"* ]] && echo hit',
            f'[[ "$(< "$log")" == *"{_NAME}"* ]]',
            f"[[ $out != *'{_NAME}' ]]",
            f'[[ $out == "{_NAME}"* ]]',
        ],
    )
    def test_it_is_taken_out(self, script: str) -> None:
        blanked = text_blanked(script)
        assert _NAME not in blanked
        assert len(blanked) == len(script)
        assert blanked.count("\n") == script.count("\n")

    @pytest.mark.parametrize(
        "script",
        [
            # A file grep opens.
            f"grep -q x '{_NAME}'",
            f"grep -f '{_NAME}' log.txt",
            f"grep -e x '{_NAME}'",
            f"grep -q -- x '{_NAME}'",
            # An option that is computed or not known may take the pattern's place.
            f"grep $flags '{_NAME}' log.txt",
            f"grep $flags -e '{_NAME}' log.txt",
            f"grep --no-such-option '{_NAME}' log.txt",
            # What it prints is used again.
            f"ls | grep '{_NAME}' | tr a a",
            f"cat $(ls | grep '{_NAME}')",
            f"cat `ls | grep '{_NAME}'`",
            f"grep '.*{_NAME}' ; cat $_",
            # Not one literal quoted word.
            f"grep -q {_NAME} log.txt",
            f'grep -q "$(cat {_NAME})" log.txt',
            # Another command's operand, or a whole name.
            f"in_file '{_NAME}'",
            f"[[ $f == {_NAME} ]] && cat $f",
            f'[[ $f == "{_NAME}" ]] && cat $f',
            f"[[ -f {_NAME} ]]",
            f"[[ $a == *$(cat {_NAME})* ]]",
            f'[ "$f" == *{_NAME} ]',
            f'echo == *"{_NAME}"*',
        ],
    )
    def test_anything_else_is_left(self, script: str) -> None:
        assert _NAME in text_blanked(script)

    def test_only_the_pattern_goes(self) -> None:
        script = f"grep -q '.*{_NAME}' log.txt; cat {_NAME}"
        assert text_blanked(script).endswith(f" log.txt; cat {_NAME}")

    def test_a_long_script_costs_little(self) -> None:
        started = time.monotonic()
        text_blanked(f"grep -q '.*{_NAME}' log.txt\n" * 5_000)
        text_blanked(f'[[ $out == *"{_NAME}"* ]]\n' * 5_000)
        unrunnable_text_spans("'a: b' \"c" * 20_000)
        assert time.monotonic() - started < 10


class TestTextNoShellCouldRun:
    @pytest.mark.parametrize(
        "text",
        ["units: .*if (...) else \\[\\]", "|mountpoint: .*: No such file", " error: *.key gone"],
    )
    @pytest.mark.parametrize("quote", ["'", '"'])
    def test_it_is_reported(self, text: str, quote: str) -> None:
        command = f"in_file -e {quote}{text}{quote}"
        assert [command[start:end] for start, end in unrunnable_text_spans(command)] == [text]

    def test_a_quoted_value_before_it_hides_nothing(self) -> None:
        command = 'in_file "${1:-$PLAY}" -e "units: .*if"'
        assert [command[start:end] for start, end in unrunnable_text_spans(command)] == [
            "units: .*if"
        ]

    def test_a_computed_double_quoted_text_is_not(self) -> None:
        assert unrunnable_text_spans('run "a: $rest *.key"') == []

    @pytest.mark.parametrize(
        "text",
        [
            "cat *.key",
            "*.key",
            "name:*.key",
            ": *.key",
            "a: ; cat *.key",
            "a: | cat *.key",
            "a: || cat *.key",
            "a: & cat *.key",
            "a:\ncat *.key",
            "a: $(cat *.key)",
            "a: `cat *.key`",
            "|| cat *.key",
            "a: <(cat *.key)",
        ],
    )
    def test_text_that_could_run_something_is_not(self, text: str) -> None:
        assert unrunnable_text_spans(f"run '{text}'") == []
