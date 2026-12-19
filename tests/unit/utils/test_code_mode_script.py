"""Reading a Code Mode REPL script for the guards (GitHub #913).

The guards judge a script by its text. Calls the script makes through
``$`...``` and ``tools.*(...)`` fire their own PreToolUse and are judged there,
with that route's exemptions, so their literal text is left out of the view the
guards scan. String escapes are decoded first, and the literal argument of a
read call is found wherever it sits, inside an inner call included.
"""

from __future__ import annotations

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
