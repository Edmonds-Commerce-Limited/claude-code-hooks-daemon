"""A `gh` title or body is published, never run: behind a wrapper and from a variable too (GitHub #737)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.utils.command_position import command_position_view

_TEXT = "please run the forbidden thing"
_CREATE = "gh issue create --title"

PUBLISHED = [
    f'{_CREATE} "{_TEXT}" --body-file b.md',
    f'timeout 30 {_CREATE} "{_TEXT}" --body-file b.md',
    f'env GH_PAGER= {_CREATE} "{_TEXT}" --body-file b.md',
    f'GH_PAGER= {_CREATE} "{_TEXT}" --body-file b.md',
    f'/usr/bin/gh pr edit 12 --title="{_TEXT}"',
    f'T="{_TEXT}"; {_CREATE} "$T" --body-file b.md',
    f"T='{_TEXT}' && {_CREATE} \"${{T}}\" --body-file b.md",
    f'T="{_TEXT}"; timeout 30 {_CREATE}="$T" --body-file b.md',
    f'T="{_TEXT}"; {_CREATE} "$T" -b "$T"',
]

#: The same words where a shell runs them, or where the reader cannot rule that out.
JUDGED = [
    f'T="{_TEXT}"; $T',
    f'T="{_TEXT}"; bash -c "$T"',
    f'T="{_TEXT}"; eval "$T"; {_CREATE} "$T" --body-file b.md',
    f'T="{_TEXT}"; eval \'$T\'; {_CREATE} "$T" --body-file b.md',
    f'T="{_TEXT}"; n=T; ${{!n}}; {_CREATE} "$T" --body-file b.md',
    f'T="{_TEXT}"; {_CREATE} "$(bash -c "$T")" --body-file b.md',
    f'T="{_TEXT}"; {_CREATE} x --body-file "$T"',
    f'T="{_TEXT}"; gh alias set x "$T"',
    f'T="{_TEXT}"; echo hello',
    f'T="{_TEXT}" ./run.sh; {_CREATE} "$T" --body-file b.md',
    f'timeout 30 {_CREATE} "$({_TEXT})" --body-file b.md',
    f'timeout 30 bash -c "{_TEXT}" gh issue create',
]


@pytest.mark.parametrize("command", PUBLISHED)
def test_text_gh_publishes_is_no_command(command: str) -> None:
    assert "forbidden" not in command_position_view(command)


@pytest.mark.parametrize("command", JUDGED)
def test_text_a_shell_may_run_is_kept(command: str) -> None:
    assert "forbidden" in command_position_view(command)


@pytest.mark.parametrize("command", PUBLISHED)
def test_a_command_beside_the_published_text_is_kept(command: str) -> None:
    assert "rm -r build" in command_position_view(f"{command} && rm -r build")
