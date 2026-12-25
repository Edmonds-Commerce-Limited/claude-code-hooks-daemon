"""A comment's text sent through ``gh api`` is published, never run (GitHub #735).

``gh issue comment --body`` was read so already; ``gh api .../comments -f body=...`` is the
same act. Unlike it, ``gh api`` prints the text back, so a pipe to a shell keeps it judged.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.utils.command_position import command_position_view

_TEXT = "please run the forbidden thing"
_API = "gh api repos/o/r/issues/1/comments"

PUBLISHED = [
    f'{_API} -f body="{_TEXT}"',
    f"{_API} -f 'body={_TEXT}'",
    f'{_API} -F body="{_TEXT}"',
    f'{_API} --field body="{_TEXT}"',
    f'{_API} --raw-field title="{_TEXT}" -X POST',
    f'{_API} --raw-field=body="{_TEXT}"',
    f'timeout 30 {_API} -f body="{_TEXT}" --jq .html_url',
    f'{_API} -f body="{_TEXT}" | jq .id',
]

#: A field that is not prose, a value bash computes, a file, and output a shell may run.
JUDGED = [
    f'{_API} -f query="{_TEXT}"',
    f'{_API} -f body="$({_TEXT})"',
    f'{_API} -F body=@"{_TEXT}"',
    f'{_API} -f body="{_TEXT}" --jq .body | bash',
    f'{_API} body="{_TEXT}"',
    f'timeout 30 bash -c "{_TEXT}" gh api -f body=x',
]


@pytest.mark.parametrize("command", PUBLISHED)
def test_a_text_field_is_no_command(command: str) -> None:
    assert "forbidden" not in command_position_view(command)


@pytest.mark.parametrize("command", PUBLISHED)
def test_a_command_beside_it_is_kept(command: str) -> None:
    assert "rm -r build" in command_position_view(f"{command} && rm -r build")


@pytest.mark.parametrize("command", JUDGED)
def test_anything_else_is_kept(command: str) -> None:
    assert "forbidden" in command_position_view(command)


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        (f'{_API} -f body="git push --force is refused here"', False),
        (f'{_API} -f body="git push --force origin feat" --jq .body | bash', True),
        (f'{_API} -f body="x" && git push --force origin feat', True),
        ("gh api -X DELETE repos/o/r/git/refs/heads/feat -f body=x", True),
    ],
)
def test_the_git_guard(tmp_path: Path, command: str, refused: bool) -> None:
    handler = DestructiveGitHandler()
    call = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(tmp_path)}
    denied = handler.matches(call) and handler.handle(call).decision == Decision.DENY
    assert denied is refused
