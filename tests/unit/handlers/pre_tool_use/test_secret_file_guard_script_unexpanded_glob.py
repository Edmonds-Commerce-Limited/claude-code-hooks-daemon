"""A glob character bash never expands is not judged as a glob (GitHub #938).

A ``.bash`` Write was refused as R-SECRET-SCRIPT-AUTHOR on a lone ``?``: the ``?`` of
``$?`` (a special parameter) and the ``?`` of a ``--format='%G?'`` placeholder (quoted
text inside a word). Read from a directory that is a link leading out of the
project, any glob-shaped word was judged as reaching a protected file. A ``?`` the
shell cannot expand as a pathname is never such a glob; a real unquoted glob still is.
Synthetic fixtures only: protected names are assembled at run time.
"""

from __future__ import annotations

from collections.abc import Iterator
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
#: The two field shapes, and other spellings whose `?` the shell never expands.
UNEXPANDED = {
    "exit-status": 'rc=0\nmake build || rc=$?\nexit "$rc"\n',
    "format-placeholder": "sig=$(git log -1 --format='%G?')\necho \"$sig\"\n",
    "pretty-placeholder": "git log -1 --pretty=format:'%G?'\n",
    "double-quoted-status": 'echo "$?"\n',
    "echo-status": "false\necho $?\n",
    "escaped": "echo what\\?\n",
    # GitHub #1190: only a file whose name begins with a dollar sign could match these.
    "escaped-parameter": 'echo "\\$*" >>"$log"\necho \\$*\necho \\$?\n',
    "stub-with-escaped-parameters": (
        'cat >"$d/stub" <<EOF\necho "\\$*" >>"$log"\nprintf "%s" \\$* \\$?\nEOF\n'
    ),
}


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path.resolve() / "proj"
    (root / "scripts").mkdir(parents=True)
    (root / ".claude").mkdir()
    (root / ".claude" / ("dummy" + _SUFFIX)).write_bytes(b"DUMMY\n")
    (root / ("x" + _SUFFIX)).write_bytes(b"DUMMY\n")
    outside = tmp_path.resolve() / "outside"
    outside.mkdir()
    (root / "linkout").symlink_to(outside, target_is_directory=True)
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


def _write(root: Path, cwd: Path, body: str) -> Decision:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(root / "scripts" / "x.bash"), "content": _SHEBANG + body},
        "cwd": str(cwd),
        # Its own transcript, so a deny here never marks the rule disclosed for another test.
        "transcript_path": str(root.parent / "transcript.jsonl"),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


class TestAQuestionMarkTheShellNeverExpands:
    @pytest.mark.parametrize("body", UNEXPANDED.values(), ids=UNEXPANDED.keys())
    def test_from_a_cwd_that_links_out_it_is_allowed(self, project: Path, body: str) -> None:
        assert _write(project, project / "linkout", body) == Decision.ALLOW

    @pytest.mark.parametrize("body", UNEXPANDED.values(), ids=UNEXPANDED.keys())
    def test_after_a_cd_into_a_link_out_it_is_allowed(self, project: Path, body: str) -> None:
        assert _write(project, project, "cd linkout\n" + body) == Decision.ALLOW

    @pytest.mark.parametrize("body", UNEXPANDED.values(), ids=UNEXPANDED.keys())
    def test_from_the_project_root_it_is_allowed(self, project: Path, body: str) -> None:
        assert _write(project, project, body) == Decision.ALLOW


class TestThePositionLeadsToTheJudgedWord:
    def test_a_literal_occurrence_before_the_glob_is_skipped(self) -> None:
        content = 'echo "$?"\nls ?\n'
        assert guard_module._token_position(content, "?") == "line 2, column 4"

    def test_a_token_with_no_expandable_occurrence_falls_back_to_the_first(self) -> None:
        assert guard_module._token_position("echo a\necho b\n", "b") == "line 2, column 6"


class TestARealGlobIsStillJudged:
    def test_an_unquoted_glob_reaching_a_protected_file_is_refused(self, project: Path) -> None:
        assert _write(project, project, f"cat .claude/*{_SUFFIX}\n") == Decision.DENY

    def test_a_partly_quoted_word_with_an_unquoted_glob_is_refused(self, project: Path) -> None:
        assert _write(project, project, f'cat ".claude"/*{_SUFFIX}\n') == Decision.DENY

    def test_a_lone_unquoted_question_mark_from_a_link_out_is_still_judged(
        self, project: Path
    ) -> None:
        assert _write(project, project / "linkout", "ls ?\n") == Decision.DENY

    def test_a_real_glob_beside_an_escaped_parameter_is_still_judged(self, project: Path) -> None:
        body = f'cat >"$d/stub" <<EOF\necho \\$* "$log"\nEOF\ncat .claude/*{_SUFFIX}\n'
        assert _write(project, project, body) == Decision.DENY

    def test_an_exit_status_beside_a_real_glob_keeps_the_glob_judged(self, project: Path) -> None:
        body = f"make || rc=$?\ncat .claude/*{_SUFFIX}\n"
        assert _write(project, project, body) == Decision.DENY


#: Text a second shell reads again: its escaped or glued glob is expanded there.
REPARSED = [
    "watch -n1 cat .claude/\\*",
    "bash -c cat\\ .claude/\\*",
    "sudo sh -c cat\\ .claude/\\*",
    "find scripts -exec sh -c cat\\ .claude/\\* \\;",
    "ssh localhost cat .claude/\\*",
    "eval cat .claude/\\*",
    "echo cat .claude/'*' | sh",
    "sh -c \"cat \".claude'/*'",
    "echo cat .claude/\\* | at now",
    "rsh localhost cat .claude/\\*",
    "oksh -c cat\\ .claude/\\*",
    "$SHELL -c cat\\ .claude/\\*",
    '"${SHELL}" -c cat\\ .claude/\\*',
    "sg staff -c cat\\ .claude/\\*",
]


def _bash(root: Path, command: str) -> Decision:
    handler = SecretFileGuardHandler()
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(root),
        "transcript_path": str(root.parent / "transcript.jsonl"),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


class TestAGlobASecondShellReadsIsJudged:
    """Guard-branch review: an escape or a quote protects a glob from ONE shell only.

    `watch`, `eval`, `ssh`, `sh -c` and kin hand the text to a shell that reads it
    again, and that shell expands the glob, so it is judged as on main.
    """

    @pytest.mark.parametrize("command", REPARSED)
    def test_it_is_refused(self, project: Path, command: str) -> None:
        assert _bash(project, command) == Decision.DENY

    @pytest.mark.parametrize("command", REPARSED)
    def test_its_glob_character_is_not_masked(self, command: str) -> None:
        assert sfm.unexpanded_globs_masked(command) == command

    def test_an_exit_status_is_still_masked_beside_a_second_shell(self) -> None:
        assert "?" not in sfm.unexpanded_globs_masked("watch -n1 'make; echo $?'")

    @pytest.mark.parametrize("command", ["cat run.sh", "git log --format='%G?' -- tools/bash"])
    def test_a_shell_name_inside_a_path_is_not_a_second_shell(self, command: str) -> None:
        assert "?" not in sfm.unexpanded_globs_masked(command + " x\\?")


class TestAnEscapedQuoteInAStringWithEscapes:
    """It does not close ``$'...'``, so what follows is read as it stands (GitHub #842)."""

    def test_quoted_option_text_after_it_is_masked(self) -> None:
        assert "?" not in sfm.unexpanded_globs_masked("a $'b\\'c' --format='%G?'")

    def test_a_glob_between_two_strings_is_kept(self) -> None:
        command = "a $'b\\'c'; d=x*; e='f'"
        assert sfm.unexpanded_globs_masked(command) == command


class TestOnlyTextNoShellRunsIsMasked:
    """A quoted glob is literal only in glued option text; a body some shell runs is not."""

    @pytest.mark.parametrize(
        "command",
        [
            "git log --format='%G?'",
            "x='a?b'",
            "echo what\\?",
            "rc=$?",
            'echo "$?"',
            "bash -c 'exit $?'",
            "echo \\$?",
        ],
    )
    def test_a_glob_character_no_shell_expands_is_masked(self, command: str) -> None:
        assert "?" not in sfm.unexpanded_globs_masked(command)

    @pytest.mark.parametrize(
        "command",
        [
            "bash -c 'cat d/*'",
            "echo 'cat d/*' | bash",
            'x "`cat d/*`"',
            "cat 'd/*'",
            "x='$(cat d/*)'",
            "x='a b/*'",
            "echo \\$x?",
        ],
    )
    def test_a_glob_character_a_shell_may_expand_is_kept(self, command: str) -> None:
        masked = sfm.unexpanded_globs_masked(command)
        assert masked == command
        assert len(masked) == len(command)
