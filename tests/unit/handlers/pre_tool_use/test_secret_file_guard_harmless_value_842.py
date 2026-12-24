"""A quoted value holding blanks and a glob is text while every use of it is harmless (#842).

``greeting="* OK ready"`` that is only printed names no file. The same value given to
``eval``, to a second shell or to an unquoted word is a command or a pathname. So it is
cleared only where every use is in the judged text. An Edit shows part of a file, so there
the file as it will be after the edit decides.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _bash,
    _judge,
    _write,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

#: Every use prints the value to the terminal or compares it as a string.
HARMLESS = {
    "printed": 'greeting="* OK ready"; printf \'%s\\r\\n\' "$greeting"\n',
    "printed-single-quotes": "greeting='* OK ready'; echo \"$greeting\"\n",
    "printed-to-stderr": "greeting='* OK ready'; echo \"$greeting\" >&2\n",
    "compared": 'greeting=\'* OK ready\'; [[ "$1" == "$greeting" ]] && echo same\n',
    "compared-in-a-single-bracket": 'greeting=\'* OK ready\'; [ "$1" = "$greeting" ]\n',
    "used-twice": 'g=\'* OK ready\'; echo "$g"; [[ -n "$g" ]] && echo "${g}"\n',
    "beside-a-substitution": 'g=\'* OK ready\'; n="$(date)"; echo "$g $n"\n',
}

#: One use runs or expands the value, hands it on, or is not to be seen.
HARMFUL = {
    "never-used": "x='cat *'\n",
    "unquoted": "x='cat *'; $x\n",
    "eval": "x='cat *'; eval \"$x\"\n",
    "second-shell": "x='cat *'; bash -c \"$x\"\n",
    "exported": "export x='cat *'; echo \"$x\"; ./run\n",
    "exported-later": "x='cat *'; echo \"$x\"; export x; ./run\n",
    "every-assignment-exported": "set -a; x='cat *'; echo \"$x\"; ./run\n",
    "piped-on": "x='cat *'; echo \"$x\" | sh\n",
    "piped-on-from-a-group": "x='cat *'; { echo \"$x\"; } | sh\n",
    "piped-on-from-a-function": "x='cat *'; f() { echo \"$x\"; }; f | sh\n",
    "written-to-a-file": "x='cat *'; echo \"$x\" > run.sh; . ./run.sh\n",
    "all-output-to-a-file": "x='cat *'; exec > run.sh; echo \"$x\"; . ./run.sh\n",
    "in-a-substitution": "x='cat *'; $(echo \"$x\")\n",
    "printed-into-a-variable": "x='cat *'; printf -v y '%s' \"$x\"; $y\n",
    "copied": 'x=\'cat *\'; y="$x"; echo "$x"; $y\n',
    "indirect": "x='cat *'; echo \"$x\"; n=x; ${!n}\n",
    "by-reference": "x='cat *'; echo \"$x\"; declare -n n=x; $n\n",
    "matched": "x='cat *'; [[ \"$x\" =~ .* ]]; $BASH_REMATCH\n",
    "in-arithmetic-test": "x='a[$(cat *)]'; [[ \"$x\" -eq 1 ]]\n",
    "handed-to-a-function": "x='cat *'; run() { $1; }; run \"$x\"\n",
    "echo-is-a-function": "x='cat *'; echo() { $1; }; echo \"$x\"\n",
    "echo-is-an-alias": "x='cat *'; alias echo=eval; echo \"$x\"\n",
    "printed-by-an-option-in-a-variable": 'x=\'cat *\'\ny=-vz\nprintf "$y" "$x"\n$z\n',
    "argument-on-a-continued-line": "f() { $1; }\nf \\\nx='a;cat *'\necho \"$x\"\n",
    "item-of-a-list": "y=(\nx='a cat *'\n)\n${y[0]}\necho \"$x\"\n",
    "echo-is-an-alias-by-its-list": (
        "shopt -s expand_aliases\nBASH_ALIASES[echo]='printf -vz %s'\nx='cat *'\necho \"$x\"\n$z\n"
    ),
    "in-a-trap": "x='cat *'; echo \"$x\"; trap '$x' EXIT\n",
}

_SHEBANG = "#!/usr/bin/env bash\n"
_USE = 'echo "$greeting"\n'
_ANCHOR = "# here\n"


def _edit_of(root: Path, before: str, old: str, new: str, *, every: bool = False) -> Decision:
    script = root / "scripts" / "x.bash"
    script.write_text(_SHEBANG + before, encoding="utf-8")
    tool_input = {
        "file_path": str(script),
        "old_string": old,
        "new_string": new,
        "replace_all": every,
    }
    return _judge(root, "Edit", tool_input)


class TestAValueOnlyPrintedOrCompared:
    @pytest.mark.parametrize("text", HARMLESS.values(), ids=HARMLESS.keys())
    def test_in_a_command_it_is_allowed(self, project: Path, text: str) -> None:
        assert _bash(project, text) == Decision.ALLOW

    @pytest.mark.parametrize("text", HARMLESS.values(), ids=HARMLESS.keys())
    def test_in_a_written_script_it_is_allowed(self, project: Path, text: str) -> None:
        assert _write(project, text) == Decision.ALLOW


class TestAValueUsedAnotherWay:
    @pytest.mark.parametrize("text", HARMFUL.values(), ids=HARMFUL.keys())
    def test_in_a_command_it_is_refused(self, project: Path, text: str) -> None:
        assert _bash(project, text) == Decision.DENY

    @pytest.mark.parametrize("text", HARMFUL.values(), ids=HARMFUL.keys())
    def test_in_a_written_script_it_is_refused(self, project: Path, text: str) -> None:
        assert _write(project, text) == Decision.DENY


class TestAnEditIsReadInItsFile:
    def test_the_value_is_allowed_where_the_file_only_prints_it(self, project: Path) -> None:
        new = "greeting='* OK ready'\n"
        assert _edit_of(project, _ANCHOR + _USE, _ANCHOR, new) == Decision.ALLOW

    def test_the_value_is_refused_where_the_file_runs_it(self, project: Path) -> None:
        new = "greeting='cat *'\n" + _USE
        assert _edit_of(project, _ANCHOR + 'eval "$greeting"\n', _ANCHOR, new) == Decision.DENY

    def test_the_value_is_refused_where_nothing_uses_it(self, project: Path) -> None:
        assert _edit_of(project, _ANCHOR, _ANCHOR, "greeting='cat *'\n") == Decision.DENY

    def test_a_text_not_found_in_the_file_is_judged_alone(self, project: Path) -> None:
        new = "greeting='* OK ready'\n" + _USE
        assert _edit_of(project, _ANCHOR, "# gone\n", new) == Decision.DENY

    def test_a_missing_file_is_judged_alone(self, project: Path) -> None:
        tool_input = {
            "file_path": str(project / "scripts" / "none.bash"),
            "old_string": _ANCHOR,
            "new_string": "greeting='* OK ready'\n" + _USE,
        }
        assert _judge(project, "Edit", tool_input) == Decision.DENY

    def test_every_replaced_place_counts(self, project: Path) -> None:
        before = _ANCHOR + _USE + "f() {\n" + _ANCHOR + "}\n"
        new = "greeting='* OK ready'\n"
        assert _edit_of(project, before, _ANCHOR, new, every=True) == Decision.ALLOW

    def test_an_arm_of_a_case_is_read_as_a_pattern(self, project: Path) -> None:
        before = 'case "$1" in\n' + _ANCHOR + "esac\n"
        assert _edit_of(project, before, _ANCHOR, "*x*) echo a ;;\n") == Decision.ALLOW

    @pytest.mark.parametrize("use", ["$greeting\n", "cat $greeting\n", "export greeting\n"])
    def test_a_later_edit_that_puts_a_printed_value_to_use_is_refused(
        self, project: Path, use: str
    ) -> None:
        before = "greeting='cat *'\n" + _USE + _ANCHOR
        assert _edit_of(project, before, _ANCHOR, use) == Decision.DENY

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ("echo", "eval"),
            ("echo", "bash -c"),
            ('greeting"\n', 'greeting" | while read y; do cat $y; done\n'),
        ],
    )
    def test_a_later_edit_beside_the_name_is_refused(
        self, project: Path, old: str, new: str
    ) -> None:
        assert _edit_of(project, "greeting='cat *'\n" + _USE, old, new) == Decision.DENY

    @pytest.mark.parametrize("use", [_USE, "echo a\n", "cat $name\n"])
    def test_a_later_edit_that_does_not_is_allowed(self, project: Path, use: str) -> None:
        before = "greeting='cat *'\n" + _USE + _ANCHOR
        assert _edit_of(project, before, _ANCHOR, use) == Decision.ALLOW

    def test_an_unrelated_edit_is_not_refused_for_the_rest_of_the_file(self, project: Path) -> None:
        assert _edit_of(project, _ANCHOR + "cat *\n", _ANCHOR, "echo a\n") == Decision.ALLOW
