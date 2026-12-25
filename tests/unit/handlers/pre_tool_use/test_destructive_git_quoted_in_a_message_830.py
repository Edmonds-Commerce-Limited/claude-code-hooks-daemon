"""Text handed to a message verb or to a daemon verb is no git command (GitHub #830)."""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_REMOVES: str = "git worktree remove --force wt-a"
_TEXT: str = f"I ran {_REMOVES} and it was refused"
_REASON: str = "On main; git branch -D refuses it"


def _matches(command: str, cwd: Path) -> bool:
    return DestructiveGitHandler().matches(
        {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
    )


@pytest.mark.parametrize(
    "command",
    [
        f"teamchat say --team t --to s <<'EOF'\n{_TEXT}\nEOF",
        f"teamchat reply 'x' --team t <<'EOF' | cut -c 1-110\n{_TEXT}\nEOF",
        f"timeout 25 teamchat reply 'x' --team t <<'EOF'\n{_TEXT}\nEOF",
        f"teamchat say --to a.1 --team t '{_TEXT}'",
        f'teamchat say --to a.1 --team t "{_TEXT}"',
        f'printf \'%s\\n\' "{_TEXT}" "$(cat notes.txt)" | teamchat say --to s',
        f'bin/hooks-daemon branch-reject request --remote-only --reasons "{_REASON}" ci/x',
        f".claude/hooks-daemon/bin/hooks-daemon branch-park x --reason '{_REASON}'",
        f"/a/b/bin/hooks-daemon branch-keep x --reason '{_REASON}' | cut -c 1-200",
    ],
)
def test_text_that_quotes_a_refused_command_is_allowed(command: str, tmp_path: Path) -> None:
    assert not _matches(command, tmp_path)


@pytest.mark.parametrize(
    "command",
    [
        _REMOVES,
        f'teamchat say --to s "$({_REMOVES})"',
        f"teamchat say --to s <<EOF\n$({_REMOVES})\nEOF",
        f"teamchat say --to s 'x'; {_REMOVES}",
        f"teamchat say --to s 'x'\n{_REMOVES}",
        f"teamchat say --to s 'x' && {_REMOVES}",
        f"bash <<'EOF'\n{_REMOVES}\nEOF",
        f"printf '%s\\n' '{_REMOVES}' | bash",
        f'printf \'%s\\n\' "{_TEXT}" "$({_REMOVES})" | teamchat say --to s',
        f'bin/hooks-daemon branch-reject request --reasons "$({_REMOVES})" x',
        f"bin/hooks-daemon branch-reject request --reasons 'x' y\n{_REMOVES}",
        f"bin/hooks-daemon branch-reject request --reasons 'x' y; {_REMOVES}",
        f"bin/hooks-daemon branch-reject request --reasons 'x' `{_REMOVES}`",
        f"other-tool branch-reject --reasons '{_REASON}' | bash",
    ],
)
def test_what_runs_is_judged_as_before(command: str, tmp_path: Path) -> None:
    assert _matches(command, tmp_path)
