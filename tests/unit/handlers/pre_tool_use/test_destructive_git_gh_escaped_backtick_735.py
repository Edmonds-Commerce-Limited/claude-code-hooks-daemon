"""An escaped backtick in a double-quoted ``gh`` body runs nothing (GitHub #735).

Bash prints it as a backtick, so the body is text like any other. A backtick that is not
escaped, and an escaped one that a nested shell reads again, still count as a command.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_destructive_git_gh_title_data_737 import _decision

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.utils.shell_segmentation import value_can_substitute

_DELETE = "gh pr close 5 -" + "d"

_TEXT = {
    "test-flag": r'gh pr create --title "x" --body "Runs \`test -d x\` first"',
    "apostrophe": r'''gh pr create --title t --body "a \`x\` b. the owner's go"''',
    "issue-comment": r'''gh issue comment 5 --body "a \`x\` b. the owner's go"''',
    "title": r'gh issue create --title "Runs \`test -d x\`" --body-file b.md',
    "escaped-dollar": r'gh pr create --title "x" --body "Runs \$(test -d x) first"',
    "quoted-delete": rf'gh pr create --title "x" --body "Never type \`{_DELETE}\` here"',
}

_RUN = {
    "backtick": 'gh pr create --title "x" --body "Runs `test -d x` first"',
    "dollar": 'gh pr create --title "x" --body "Runs $(test -d x) first"',
    "escaped-backslash": r'gh pr create --title "x" --body "Runs \\`test -d x\\` first"',
    "one-of-two": rf'gh pr create --title "x" --body "Runs \`a\` and `{_DELETE}`"',
    "nested-shell": rf'bash -c "gh pr create --title x --body \"\`{_DELETE}\`\""',
    "nested-shell-split-quotes": rf'bash -c "gh pr create --title x --body "\`{_DELETE}\`""',
    "beside-it": rf'gh pr create --title "x" --body "Runs \`test -d x\`"; {_DELETE}',
}


@pytest.mark.parametrize("name", _TEXT)
def test_text_with_an_escaped_opener_is_allowed(name: str, tmp_path: Path) -> None:
    decision, reason = _decision(_TEXT[name], tmp_path)

    assert decision == Decision.ALLOW, reason


@pytest.mark.parametrize("name", _RUN)
def test_a_command_the_shell_runs_is_still_refused(name: str, tmp_path: Path) -> None:
    assert _decision(_RUN[name], tmp_path)[0] == Decision.DENY


@pytest.mark.parametrize(
    ("value", "runs"),
    [
        (r'"a \`x\` b"', False),
        (r'"a \$(x) b"', False),
        (r'"a \\\`x\\\` b"', False),
        (r'"a \\`x\\` b"', True),
        (r'"a \\$(x) b"', True),
        (r'"a \`x\` `y`"', True),
        (r"\"\`x\`\"", True),
        (r"\`x\`", True),
    ],
)
def test_only_an_opener_bash_acts_on_counts(value: str, runs: bool) -> None:
    assert value_can_substitute(value) is runs
