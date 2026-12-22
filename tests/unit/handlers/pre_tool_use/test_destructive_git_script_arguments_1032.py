"""A quoted literal handed to a script an interpreter runs is that script's data (GitHub #1032).

`python split.py "git push --delete ..."` runs `split.py` with the string as an argument;
the shell runs no git there. The rule is narrow: only a script interpreter (python, node,
ruby, perl, php) running a script FILE or a `-m` module, never `-c`/`-e` code. A shell,
`xargs`, `env`/`timeout`-style runners, a pipe into a shell and an expanding argument all
keep the text judged as written.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler


def _decision(command: str, cwd: Path) -> Decision:
    handler = DestructiveGitHandler()
    hook_input = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


class TestAScriptArgumentIsData:
    @pytest.mark.parametrize(
        "command",
        [
            # The issue's command, with placeholder paths.
            'cd /p/clone && timeout 100 /p/venv/bin/python ../split.py "git push --delete '
            '(unverified remote ref deletion)" "blocks Read of a DETAIL artefact" > ../s.txt 2>&1',
            "python3 tools/report.py 'git reset --hard'",
            "python -u -m tools.report 'git push origin --delete topic'",
            "node scripts/title.js 'git checkout -- f.txt'",
            "/usr/bin/perl tools/x.pl 'git stash drop'",
            'ruby tools/x.rb "git clean -fd"',
        ],
    )
    def test_the_quoted_text_is_not_a_git_command(self, tmp_path: Path, command: str) -> None:
        assert _decision(command, tmp_path) == Decision.ALLOW


class TestAPrintedNoteToTeamchatIsData:
    """The live case added to #1032: a note quoting a chain, printed into `teamchat reply`."""

    @pytest.mark.parametrize(
        "command",
        [
            "printf '%s\\n' \"note: git clone u d && cd d && git checkout --quiet --detach "
            "abc123\" | timeout 20 teamchat reply 'id'",
            "printf '%s\\n' \"note: git clone u d && cd d && git checkout --quiet --detach "
            "abc123\" | teamchat reply 'id'",
        ],
    )
    def test_the_note_is_not_a_checkout(self, tmp_path: Path, command: str) -> None:
        assert _decision(command, tmp_path) == Decision.ALLOW

    def test_a_note_piped_to_a_shell_is_still_judged(self, tmp_path: Path) -> None:
        assert _decision("printf '%s\\n' 'git checkout -- f' | sh", tmp_path) == Decision.DENY


class TestEveryRunnerStaysJudged:
    @pytest.mark.parametrize(
        "command",
        [
            'bash -c "git push --delete origin x"',
            "xargs git push --delete origin < names.txt",
            "sh <<< 'git push origin :x'",
            "python -c 'print(1)' 'git reset --hard'",
            "node -e 'x' 'git reset --hard'",
            "perl -e 'x' 'git reset --hard'",
            "python split.py 'git reset --hard' | sh",
            'python split.py "$(git reset --hard)"',
            'python split.py "git reset --hard $X"',
            "timeout 5 'git reset --hard'",
            "env 'git reset --hard'",
            "python split.py x && git reset --hard",
        ],
    )
    def test_a_command_that_may_run_the_text_is_denied(
        self, tmp_path: Path, command: str
    ) -> None:
        assert _decision(command, tmp_path) == Decision.DENY
