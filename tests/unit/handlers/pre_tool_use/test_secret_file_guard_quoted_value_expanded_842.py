"""A glob quoted into a variable is judged when the variable is used unquoted (GitHub #842).

Quotes keep a glob from the assignment, not from a later ``$x``: bash expands the value of an
unquoted variable as a pathname. ``x='*'; cat $x`` reads what ``cat *`` reads. A use bash does
not expand (inside double quotes, inside ``[[ ]]``) leaves the value a plain string.
Synthetic fixtures only: protected names are assembled at run time.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    _bash,
    _write,
)
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_string_patterns_842 import (
    project as project,
)

from claude_code_hooks_daemon.core import Decision

#: The value reaches bash's pathname expansion through an unquoted use.
EXPANDED = {
    "single-quoted": "x='*'; cat $x\n",
    "double-quoted": 'x="*"; cat $x\n',
    "escaped": "x=\\*; cat $x\n",
    "braces": "x='*'; cat ${x}\n",
    "default": "x='*'; cat ${x:-a}\n",
    "on-its-own-line": "x='*'\ncat $x\n",
    "for-words": "x='*'\nfor f in $x; do cat \"$f\"; done\n",
    "exported": "export x='*'; cat $x\n",
    "local": "f() { local x='*'; cat $x; }; f\n",
    "array-item": "x=('*'); cat ${x[@]}\n",
    "second-array-item": "x=(a '*'); cat ${x[1]}\n",
    "in-a-substitution": "x='*'; n=$(cat $x)\n",
    "in-a-quoted-substitution": "x='*'; n=\"$(cat $x)\"\n",
    "in-backticks": "x='*'; n=`cat $x`\n",
    "in-quoted-backticks": "x='*'; n=\"`cat $x`\"\n",
    "after-a-quoted-use": "x='*'; echo \"$x\"; cat $x\n",
    "part-of-a-word": "x='*'; cat ./$x\n",
    "appended": "x=''; x+='*'; cat $x\n",
    "matched-by-a-regex": "[[ '*' =~ .+ ]]; cat $BASH_REMATCH\n",
    # Bash expands the whole word, in the folder its other parts name.
    "behind-a-folder": "g='x*'; cat real/$g\n",
    "behind-part-of-a-name": "g='al/x*'; cat re$g\n",
    "behind-another-variable": "a=real/; b='x*'; cat $a$b\n",
    "behind-a-variable-still-empty": "g='real/x*'; cat $a$g; a=b\n",
    "printed-by-a-substitution": "x='*'; cat $(echo \"$x\")\n",
    "before-more-text": "g='re*'; cat $g/x*\n",
    "folder-in-a-value": 'd=real; g="$d/x*"; cat $g\n',
    "in-a-heredoc-substitution": "x='*'; cat <<E\n$(cat $x)\nE\n",
    "in-heredoc-backticks": "x='*'; cat <<E\n`cat $x`\nE\n",
    "assigned-as-a-quoted-word": 'export "x=*"; cat $x\n',
    "declared-as-a-quoted-word": "declare 'x=*'; cat $x\n",
    "assigned-by-a-default": ": ${x:='*'}; cat $x\n",
    "alternative-text": "x=a; cat ${x:+*}\n",
    "replacement-text": "x=QQ; cat ${x//QQ/*}\n",
    "in-a-shell-body": "bash -c 'x=\"*\"; cat $x'\n",
    "in-a-double-quoted-shell-body": "bash -c \"x='*'; cat \\$x\"\n",
    "in-an-eval-body": "eval 'x=\"*\"; cat $x'\n",
    "in-a-heredoc-shell-body": "bash <<'E'\nx='*'; cat $x\nE\n",
    "through-another-variable": "x='*'; y=$x; cat $y\n",
}

#: The value stays a string.
KEPT = {
    "unused": "x='*'\n",
    "quoted-use": "x='*'; echo \"$x\"\n",
    "quoted-braces": "x='*'; echo \"${x}\"\n",
    "quoted-use-in-a-quoted-substitution": 'x=\'*\'; n="$(grep -c "$x" f.txt)"\n',
    # The same verdict as the glob typed there: `cat $1/x*` is allowed.
    "behind-an-unknown-variable": "g='/x*'; cat $1$g\n",
    "in-a-folder-without-it": "g='*'; cat scripts/$g\n",
    "subject-of-a-case": "x='*'; case $x in a) echo a;; esac\n",
    "here-string": "x='*'; cat <<< $x\n",
    "heredoc-text": "x='*'; cat <<E\n$x\nE\n",
    "right-side-of-a-test": "x='.*'; [[ $b =~ $x ]] && echo y\n",
    "name-in-single-quotes": "x='*'; awk '{ print $x }' f.txt\n",
    "another-name": "x='*'; echo $xy\n",
    "escaped-dollar": "x='*'; echo \\$x\n",
    "in-a-comment": "x='*' # not $x\n",
}


class TestAValueUsedUnquoted:
    @pytest.mark.parametrize("text", EXPANDED.values(), ids=EXPANDED.keys())
    def test_in_a_command_it_is_refused(self, project: Path, text: str) -> None:
        assert _bash(project, text) == Decision.DENY

    @pytest.mark.parametrize("text", EXPANDED.values(), ids=EXPANDED.keys())
    def test_in_a_written_script_it_is_refused(self, project: Path, text: str) -> None:
        assert _write(project, text) == Decision.DENY


class TestAValueThatStaysAString:
    @pytest.mark.parametrize("text", KEPT.values(), ids=KEPT.keys())
    def test_in_a_command_it_is_allowed(self, project: Path, text: str) -> None:
        assert _bash(project, text) == Decision.ALLOW

    @pytest.mark.parametrize("text", KEPT.values(), ids=KEPT.keys())
    def test_in_a_written_script_it_is_allowed(self, project: Path, text: str) -> None:
        assert _write(project, text) == Decision.ALLOW
