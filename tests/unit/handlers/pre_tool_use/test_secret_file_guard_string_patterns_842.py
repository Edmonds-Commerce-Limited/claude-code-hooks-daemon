"""A pattern bash matches against a string is not judged as a pathname glob (GitHub #842).

A ``.bash`` Write was refused as R-SECRET-SCRIPT-AUTHOR on the lone ``*`` of a ``case``
default arm. Bash matches a ``case`` item and every word inside ``[[ ]]`` against a string
and never expands them, so neither reaches a file. Two routes read such a ``*``: the index
of protected files (any protected file in the directory satisfies it) and a link that leads
to one, so every case runs against a project with each. A glob bash does expand, in the same
text or in the arm's own commands, is still refused.
Synthetic fixtures only: protected names are assembled at run time.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.evaluation_deadlines import lengthen_deadlines
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import link_index, path_exclusion, protected_file_index
from claude_code_hooks_daemon.utils import secret_file_matching as sfm

_SUFFIX = "." + "sec" + "ret"
_SHEBANG = "#!/usr/bin/env bash\n"
_BY_NAME = "a protected file in the root"
_BY_LINK = "a link to a protected file in the root"

#: Text whose every glob character bash matches against a string.
MATCHED_AGAINST_A_STRING = {
    "default-arm": 'case "$1" in a) echo a;; *) echo no;; esac\n',
    "default-arm-on-its-own-line": 'case "$1" in\n  a)\n    echo a\n    ;;\n  *)\n    echo no\n    ;;\nesac\n',
    "alternatives": 'case "$1" in -h|--help|h*) echo h;; ?|[ab]*) echo b;; esac\n',
    "open-parenthesis": 'case "$1" in (x*) echo x;; (*) echo no;; esac\n',
    "last-arm-without-terminator": 'case "$1" in a) echo a;; *) echo no\nesac\n',
    "fall-through": 'case "$1" in a*) echo a;& b*) echo b;;& *) echo c;; esac\n',
    "in-a-loop": 'while [ $# -gt 0 ]; do case "$1" in -v) v=1;; *) break;; esac; shift; done\n',
    "in-a-function": 'parse() {\n  case "$1" in\n    *) return 1 ;;\n  esac\n}\n',
    "nested": 'case "$1" in a) case "$2" in *) echo n;; esac;; *) echo no;; esac\n',
    "in-a-substitution": 'v=$(case "$1" in a) echo a;; *) echo no;; esac)\necho "$v"\n',
    "in-a-quoted-substitution": 'v="$(case "$1" in a) echo a;; *) echo no;; esac)"\necho "$v"\n',
    "after-a-comment": '# the default (all others)\ncase "$1" in # which\n  *) echo no;; # none\nesac\n',
    "test-equal": '[[ "$b" == *"f"* ]] && echo y\n',
    "test-single-equal": '[[ "$b" = *"f"* ]] && echo y\n',
    "test-not-equal": '[[ "$b" != *"f"* ]] && echo y\n',
    "test-plain-words": '[[ "$err" == *"find: a warning"* ]] && echo y\n',
    "test-grouped": '[[ $a -ne 0 && ($b == *"f"* || $b == *"g ("*) ]] && echo y\n',
    "test-after-or": '[[ $a || $b == *y* || "$c" == *z* ]] && echo y\n',
    "test-regex": "[[ $b =~ ^(a|b)*$ ]] && echo y\n",
    "test-in-an-if": "if [[ $b == * ]]; then echo y; fi\n",
    "test-negated": "if ! [[ $b == * ]]; then echo y; fi\n",
    "escaped-blank-before-the-star": ('stops() { [[ "$(live_facts)" != *stops=[01]\\ * ]]; }\n'),
    "alternatives-with-blanks": (
        'case "${1:-}" in lease | abort | abort-run) ;; *) return 1 ;; esac\n'
    ),
    "beside-a-second-shell": (
        'case "$1" in a) flock l true;; *) ssh h true;; esac\n[[ "$b" == *"f"* ]] && echo y\n'
    ),
}

#: Text where bash does expand a glob, beside or inside one that is matched against a string.
EXPANDED = {
    "in-the-arm": 'case "$1" in *) cat *;; esac\n',
    "in-the-arm-after-a-newline": 'case "$1" in\n  *)\n    cat *\n    ;;\nesac\n',
    "after-the-case": 'case "$1" in *) echo no;; esac\ncat *\n',
    "before-the-case": 'cat *\ncase "$1" in *) echo no;; esac\n',
    "substitution-in-the-subject": 'case "$(cat *)" in *) echo no;; esac\n',
    "substitution-in-the-pattern": 'case "$1" in $(cat *)) echo no;; esac\n',
    "backticks-in-the-pattern": 'case "$1" in `cat *`) echo no;; esac\n',
    "substitution-in-the-test": '[[ "$b" == $(cat *) ]] && echo y\n',
    "quoted-substitution-in-the-test": '[[ "$b" == "$(cat *)" ]] && echo y\n',
    "after-the-test": "[[ $b == * ]] && cat *\n",
    "single-bracket": '[ "$b" == * ] && echo y\n',
    "for-words": 'for f in *; do cat "$f"; done\n',
    "array": 'x=(*); cat "${x[@]}"\n',
    "shell-body": "bash -c 'cat *'\n",
    "case-as-an-argument": "(echo case x in *)\n",
    "keyword-as-an-argument": "(echo do case x in *)\n",
    "case-in-an-array": 'x=(case a in *); cat "${x[@]}"\n',
    "test-as-an-argument": "cat [[ * ]]\n",
    "quoted-case-is-a-command": "('case' x in *)\n",
    "escaped-case-is-a-command": "(\\case x in *)\n",
    "aliased-case": "shopt -s expand_aliases\nalias case=cat\n(case x in *)\n",
    "text-of-a-heredoc-shell": "bash <<'EOF'\ncat *\nEOF\n",
    # A command inside the pattern's own text.
    "in-arithmetic": "[[ $(( $(cat * | wc -c) )) -gt 0 ]]\n",
    "in-quoted-arithmetic": '[[ "$(( $(cat * | wc -c) ))" -gt 0 ]]\n',
    "in-arithmetic-backticks": "[[ $(( `cat * | wc -c` )) -gt 0 ]]\n",
    "in-an-offset": "[[ ${x:$(( $(cat * | wc -c) ))} ]]\n",
    "in-arithmetic-of-a-case-pattern": "case 1 in $(( $(cat * | wc -c) ))) :;; esac\n",
    "in-a-quoted-group": '[[ a == +("$(cat *)") ]]\n',
    "in-a-brace-command": "[[ -n ${ cat *; } ]]\n",
    "in-a-brace-pipe-command": "[[ -n ${| cat *; } ]]\n",
    # The pattern's text is kept, and expanded after it.
    "assigned-by-default": "[[ -n ${y:=*} ]]; cat $y\n",
    "assigned-by-default-in-quotes": '[[ -n "${y:=*}" ]]; cat $y\n',
    "assigned-by-default-in-a-case": "case a in ${y=*}) :;; esac; cat $y\n",
    "matched-text": "[[ * =~ .+ ]]; cat $BASH_REMATCH\n",
    # Bash reads the quoted text of an arithmetic operand as an expression.
    "quoted-subscript": "[[ 'a[$(cat * | wc -c)]' -eq 0 ]]\n",
    "escaped-subscript": '[[ "a[\\$(cat * | wc -c)]" -eq 0 ]]\n',
    "subscript-split-after-the-dollar": "[[ \"a[$\"'(cat * | wc -c)]' -eq 0 ]]\n",
    "tested-subscript-split-after-the-dollar": "[[ -v 'a['\"$\"'(cat * | wc -c)]' ]]\n",
    # Bash joins a line continuation before it reads the word.
    "joined-end-of-test": "[[ a == b ]\\\n]\ncat *\n[[ a ]]\n",
    "joined-end-of-case": "(case x in x) echo;; es\\\nac|{cat,*})\nesac\n",
    "joined-substitution": '[[ a == "$\\\n(cat *)" ]]\n',
    # The heredoc ends where bash ends it.
    "heredoc-with-a-joined-line": "cat <<E >/dev/null\nfoo\\\nE\n[[ a ==\nE\ncat * ]]\n",
    "heredoc-with-a-backslash-delimiter": "cat <<'E\\E'\nEE\n[[ a ==\nE\\E\ncat * ]]\n",
    # A shell without `[[` runs these commands.
    "command-after-or-in-a-test": "[[ a == b || cat == * ]]\n",
    "command-after-a-pipe-in-a-test": "[[ a == b | cat * ]]\n",
    "command-on-the-next-line-of-a-test": "[[ a\ncat * ]]\n",
}

#: Matched against a string in bash, but expanded by a shell without `[[` or `$'...'`.
EXPANDED_BY_ANOTHER_SHELL = {
    "quoted-word-after-or": '[[ $a || "cat" == * ]]\n',
    "quoted-word-after-a-negation": '[[ a == b || ! "cat" == * ]]\n',
    "variable-after-or": "c=cat; [[ a || $c == * ]]\n",
    "substitution-after-or": "[[ a || $(echo cat) == * ]]\n",
    "dollar-and-a-quoted-backslash": "case '$\\' in $'\\') cat *;; esac #'*) :;; esac\n",
}


@pytest.fixture(params=[_BY_NAME, _BY_LINK])
def project(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    root = tmp_path.resolve() / "proj"
    (root / "scripts").mkdir(parents=True)
    (root / "real").mkdir()
    protected = root / "real" / ("x" + _SUFFIX)
    protected.write_bytes(b"DUMMY\n")
    if request.param == _BY_LINK:
        (root / "lnk").symlink_to(protected)
    else:
        (root / ("y" + _SUFFIX)).write_bytes(b"DUMMY\n")
    monkeypatch.chdir("/")
    protected_file_index.reset_index_cache()
    link_index.reset_link_indexes()
    lengthen_deadlines(monkeypatch)
    with (
        patch.object(guard_module, "resolve_project_root", return_value=str(root)),
        patch.object(sfm, "resolve_project_root", return_value=str(root)),
        patch.object(path_exclusion, "resolve_project_root", return_value=str(root)),
    ):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    link_index.reset_link_indexes()
    protected_file_index.reset_index_cache()


def _judge(root: Path, tool: str, tool_input: Mapping[str, object]) -> Decision:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": tool,
        "tool_input": tool_input,
        "cwd": str(root),
        # Its own transcript, so a deny here never marks the rule disclosed for another test.
        "transcript_path": str(root.parent / "transcript.jsonl"),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


def _write(root: Path, body: str) -> Decision:
    path = str(root / "scripts" / "x.bash")
    return _judge(root, "Write", {"file_path": path, "content": _SHEBANG + body})


def _edit(root: Path, body: str) -> Decision:
    path = str(root / "scripts" / "x.bash")
    return _judge(root, "Edit", {"file_path": path, "old_string": "x", "new_string": body})


def _bash(root: Path, command: str) -> Decision:
    return _judge(root, "Bash", {"command": command})


_MATCHED = pytest.mark.parametrize(
    "text", MATCHED_AGAINST_A_STRING.values(), ids=MATCHED_AGAINST_A_STRING.keys()
)
_EXPANDED = pytest.mark.parametrize("text", EXPANDED.values(), ids=EXPANDED.keys())


class TestAPatternMatchedAgainstAString:
    @_MATCHED
    def test_in_a_written_script_it_is_allowed(self, project: Path, text: str) -> None:
        assert _write(project, text) == Decision.ALLOW

    @_MATCHED
    def test_in_an_edit_it_is_allowed(self, project: Path, text: str) -> None:
        assert _edit(project, text) == Decision.ALLOW

    @_MATCHED
    def test_in_a_command_it_is_allowed(self, project: Path, text: str) -> None:
        assert _bash(project, text) == Decision.ALLOW


_ANOTHER_SHELL = pytest.mark.parametrize(
    "text", EXPANDED_BY_ANOTHER_SHELL.values(), ids=EXPANDED_BY_ANOTHER_SHELL.keys()
)


class TestAGlobAnotherShellExpands:
    @_ANOTHER_SHELL
    @pytest.mark.parametrize("shebang", ["#!/bin/sh\n", "#!/usr/bin/env dash\n", ""])
    def test_in_a_script_no_line_gives_to_bash_it_is_refused(
        self, project: Path, shebang: str, text: str
    ) -> None:
        path = str(project / "scripts" / "x.sh")
        written = _judge(project, "Write", {"file_path": path, "content": shebang + text})
        assert written == Decision.DENY

    def test_the_refusal_names_the_line_and_column_in_the_file(self, project: Path) -> None:
        content = "echo $*\n[[ $a == b || $b == * ]]\n"
        hook_input = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(project / "scripts" / "x.sh"), "content": content},
            "cwd": str(project),
            "transcript_path": str(project.parent / "transcript.jsonl"),
        }
        handler = SecretFileGuardHandler()
        assert handler.matches(hook_input)
        assert "line 2, column 21" in str(handler.handle(hook_input).reason)

    @_ANOTHER_SHELL
    def test_in_a_file_fed_to_a_shell_it_is_refused(self, project: Path, text: str) -> None:
        (project / "scripts" / "x.sh").write_text(text)
        assert _bash(project, "sh < scripts/x.sh") == Decision.DENY

    def test_in_the_argument_of_a_shell_call_it_is_refused(self, project: Path) -> None:
        path = str(project / "scripts" / "x.py")
        content = "import os\nos.system('c=cat; [[ a || $c == * ]]')\n"
        assert _judge(project, "Write", {"file_path": path, "content": content}) == Decision.DENY


class TestAGlobBashExpands:
    @_EXPANDED
    def test_in_a_written_script_it_is_refused(self, project: Path, text: str) -> None:
        assert _write(project, text) == Decision.DENY

    @_EXPANDED
    def test_in_a_command_it_is_refused(self, project: Path, text: str) -> None:
        assert _bash(project, text) == Decision.DENY
