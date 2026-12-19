"""Reading a Code Mode REPL script for the guards (GitHub #913).

The guards judge a script by its text. Calls the script makes through
``$`...``` and ``tools.*(...)`` fire their own PreToolUse and are judged there,
with that route's exemptions, so their literal text is left out of the view the
guards scan. String escapes are decoded first, and the literal argument of a
read call is found wherever it sits, inside an inner call included.
"""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.code_mode_script import (
    read_call_literals,
    script_scan_views,
)


def _joined(code: str) -> str:
    return "\n".join(script_scan_views(code))


class TestInnerCallsAreLeftOut:
    @pytest.mark.parametrize(
        "code",
        [
            "const m = await $`bin/hooks-daemon secret-meta conf/app.keep-out`.text();",
            "await tools.Bash({command: 'bin/hooks-daemon secret-meta conf/app.keep-out'});",
            'await tools.Read({ file_path: "conf/app.keep-out" })',
            "await tools . Grep ( {pattern: 'x', path: 'conf/app.keep-out'} )",
        ],
    )
    def test_the_inner_call_text_is_not_in_the_view(self, code: str) -> None:
        assert "app.keep-out" not in _joined(code)

    def test_text_outside_the_inner_call_stays(self) -> None:
        code = "await $`echo hi`;\nconst p = 'conf/app.keep-out';"

        assert "conf/app.keep-out" in _joined(code)

    def test_an_expression_inside_a_dollar_template_stays(self) -> None:
        code = "await $`cat ${'conf/app.keep-out'}`;"

        assert "conf/app.keep-out" in _joined(code)

    def test_a_dollar_template_without_the_tag_is_ordinary_text(self) -> None:
        code = "const s = `conf/app.keep-out`;"

        assert "conf/app.keep-out" in _joined(code)

    def test_an_identifier_ending_in_dollar_is_not_the_tag(self) -> None:
        code = "const s = x$`conf/app.keep-out`;"

        assert "conf/app.keep-out" in _joined(code)


class TestEscapesAreDecoded:
    @pytest.mark.parametrize(
        "code",
        [
            "file('conf/app\\x2ekeep-out')",
            "file('conf/app\\u002ekeep-out')",
            "file('conf/app\\u{2e}keep-out')",
            'file("conf/app\\.keep-out")',
            "file(`conf/app\\x2ekeep-out`)",
        ],
    )
    def test_the_decoded_literal_is_in_the_view(self, code: str) -> None:
        assert "conf/app.keep-out" in _joined(code)


class TestReadCallLiterals:
    @pytest.mark.parametrize(
        "code",
        [
            "await file('conf/app.keep-out').text()",
            'await file( "conf/app.keep-out" ).json()',
            "require('fs').readFileSync('conf/app.keep-out', 'utf8')",
            "await fs.promises.readFile(`conf/app.keep-out`)",
            "await tools.Bash({command: 'cat ' + await file('conf/app.keep-out').text()})",
            "await $`echo ${await file('conf/app.keep-out').text()}`",
            "file('conf/app\\x2ekeep-out').lines()",
        ],
    )
    def test_the_read_argument_is_found(self, code: str) -> None:
        assert "conf/app.keep-out" in read_call_literals(code)

    @pytest.mark.parametrize(
        "code",
        [
            "await write('conf/app.keep-out', body)",
            "await edit('conf/app.keep-out', a, b)",
            "const profile = 'conf/app.keep-out';",
            "await file(p).text()",
            "myfile('conf/app.keep-out')",
        ],
    )
    def test_no_read_argument_is_found(self, code: str) -> None:
        assert "conf/app.keep-out" not in read_call_literals(code)


class TestUnreadableScriptsFailClosed:
    @pytest.mark.parametrize(
        "code",
        [
            "await tools.Read({file_path: 'conf/app.keep-out'",
            "await $`cat conf/app.keep-out",
            "const s = 'conf/app.keep-out",
        ],
    )
    def test_the_whole_text_is_scanned(self, code: str) -> None:
        assert "conf/app.keep-out" in _joined(code)


class TestLinearTime:
    """CodeQL py/redos on the fallback pattern: no input makes the reader backtrack."""

    def test_an_unreadable_script_of_many_escapes_is_read_quickly(self) -> None:
        code = 'file("' + "\\a" * 50_000 + "\nunterminated 'quote"

        started = time.process_time()
        read_call_literals(code)
        assert time.process_time() - started < 2.0

    def test_many_literals_in_a_long_script_are_read_quickly(self) -> None:
        code = "const x = 'a';\n" * 20_000

        started = time.process_time()
        read_call_literals(code)
        script_scan_views(code)
        assert time.process_time() - started < 4.0

    def test_a_name_ending_in_a_read_call_name_is_not_a_read(self) -> None:
        code = "my" + "file" + "(" + " " * 300 + "'conf/app.keep-out')"

        assert "conf/app.keep-out" not in read_call_literals(code)


class TestNothingToPadPast:
    """PR #924 review: whitespace and comments between the call and its literal hide nothing."""

    @pytest.mark.parametrize(
        "code",
        [
            "await file(" + " " * 300 + "'conf/app.keep-out').text()",
            "await file(" + "\n" * 300 + "'conf/app.keep-out').text()",
            "await file(/* a comment */'conf/app.keep-out').text()",
            "await file( // a comment\n 'conf/app.keep-out').text()",
            "await file /* x */ ( /* y */ 'conf/app.keep-out').text()",
            "await tools.Bash({command: 'echo ' + await file("
            + " " * 300
            + "'conf/app.keep-out')})",
        ],
    )
    def test_the_read_argument_is_found(self, code: str) -> None:
        assert "conf/app.keep-out" in read_call_literals(code)

    @pytest.mark.parametrize(
        "code",
        [
            "await file(/* a comment */'conf/app.keep-out').text(",
            "await file( // c\n 'conf/app.keep-out').text(); const s = 'open",
            "await file(" + " " * 300 + "'conf/app.keep-out'); const s = 'open",
        ],
    )
    def test_the_read_argument_is_found_in_an_unreadable_script(self, code: str) -> None:
        assert "conf/app.keep-out" in read_call_literals(code)

    def test_a_long_comment_run_is_read_quickly(self) -> None:
        code = "file(" + "/* x */" * 20_000 + "'a'); const s = 'open"

        started = time.process_time()
        read_call_literals(code)
        assert time.process_time() - started < 2.0


class TestCommentsAndRegexes:
    def test_a_quote_in_a_comment_does_not_open_a_string(self) -> None:
        code = "// don't\nawait $`echo conf/app.keep-out`;\nconst p = 'conf/other.keep-out';"

        view = _joined(code)
        assert "conf/app.keep-out" not in view
        assert "conf/other.keep-out" in view

    def test_a_quote_in_a_regex_does_not_open_a_string(self) -> None:
        code = "const r = /'/g;\nawait $`echo conf/app.keep-out`;\nconst p = 'conf/b.keep-out';"

        view = _joined(code)
        assert "conf/app.keep-out" not in view
        assert "conf/b.keep-out" in view

    @pytest.mark.parametrize("keyword", ["return", "typeof", "case", "in", "of", "void", "yield"])
    def test_a_slash_after_a_keyword_opens_a_regex(self, keyword: str) -> None:
        code = f"x = {keyword} /'/.test(s); await $`echo conf/app.keep-out`;"

        assert "conf/app.keep-out" not in _joined(code)

    def test_a_slash_after_an_identifier_is_still_division(self) -> None:
        code = (
            "const half = total / 2; const p = 'conf/b.keep-out'; await $`echo conf/app.keep-out`;"
        )

        view = _joined(code)
        assert "conf/app.keep-out" not in view
        assert "conf/b.keep-out" in view

    @pytest.mark.parametrize(
        "operand",
        ["return 'x' / 2", "return `x` / 2", "return /x/ / 2", "o.in / 2", "o.return / 2"],
    )
    def test_a_slash_after_a_keyword_operand_or_a_property_is_division(self, operand: str) -> None:
        code = f"y = {operand}; const p = 'conf/b.keep-out'; await $`echo conf/app.keep-out`;"

        view = _joined(code)
        assert "conf/app.keep-out" not in view
        assert "conf/b.keep-out" in view

    def test_a_keyword_suffix_of_an_identifier_is_not_a_keyword(self) -> None:
        code = (
            "const r = noreturn / 2; const p = 'conf/b.keep-out'; await $`echo conf/app.keep-out`;"
        )

        view = _joined(code)
        assert "conf/app.keep-out" not in view
        assert "conf/b.keep-out" in view
