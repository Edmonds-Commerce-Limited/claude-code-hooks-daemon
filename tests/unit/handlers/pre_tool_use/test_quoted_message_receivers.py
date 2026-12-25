"""Plan 00651 Phase 1 (GitHub #486): a message piped to teamchat is not a command.

``printf '%s\\n' 'use git checkout <ref> -- <path>' | timeout 30 teamchat reply
...`` was denied by destructive_git as "runs more than the one git checkout":
teamchat was not a known receiver, so the printf text was kept as a command.
destructive_git and git_stash now opt in to ``message_receivers``, which counts
a bare teamchat message verb as a stage that only posts its stdin.

Every allow has an executing twin that must still be denied: a shell or other
executor receiving the text, a teamchat look-alike, a wrapped or path-named
teamchat (Plan 00651 Decisions 3 and 5), and a real checkout or stash.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.handlers.pre_tool_use.git_stash import GitStashHandler
from claude_code_hooks_daemon.utils.command_position import (
    command_position_argument_segments,
    command_position_segments,
    command_position_view,
)

_CHECKOUT = "'use git checkout main -- src/x.py'"
_STASH = "'run git stash before you pull'"
#: The live #486 reproduction, verbatim in shape.
_LIVE_486 = f"printf '%s\\n' {_CHECKOUT} | timeout 30 teamchat reply 'm1' --team t"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with a local change, so a real checkout would lose work."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "x.py").write_text("x = 1\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "commit",
            "-qm",
            "i",
        ],
        check=True,
    )
    (tmp_path / "src" / "x.py").write_text("x = 2\n")
    return tmp_path


def _allowed(handler: Any, command: str, cwd: Path) -> bool:
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
    return (not handler.matches(event)) or handler.handle(event).decision == Decision.ALLOW


class TestMessagesToTeamchatAreAllowed:
    @pytest.mark.parametrize(
        "command",
        [
            _LIVE_486,
            f"printf '%s\\n' {_CHECKOUT} | teamchat reply m1",
            f"echo {_CHECKOUT} | teamchat reply m1",
            f"echo {_CHECKOUT} | teamchat reply m1 2>&1",
            f"printf '%s\\n' {_CHECKOUT} | nice -n 5 teamchat say ops",
            f"printf '%s\\n' {_CHECKOUT} | teamchat say ops && echo sent",
            "printf '%s\\n' 'git checkout -- .' | teamchat say ops",
            "printf '%s\\n' 'git reset --hard origin/main' | teamchat say ops",
            "teamchat reply m1 'git checkout main -- src/x.py'",
        ],
    )
    def test_destructive_git_allows(self, command: str, repo: Path) -> None:
        assert _allowed(DestructiveGitHandler(), command, repo)

    @pytest.mark.parametrize(
        "command",
        [
            f"printf '%s\\n' {_STASH} | timeout 30 teamchat reply 'm1' --team t",
            f"echo {_STASH} | teamchat say ops 2>&1",
            "printf '%s\\n' 'git stash' | teamchat say ops",
            "teamchat reply m1 'git stash'",
        ],
    )
    def test_git_stash_allows(self, command: str, repo: Path) -> None:
        assert _allowed(GitStashHandler(), command, repo)


_CHECKOUT_DENIES = [
    "printf 'git checkout main -- src/x.py' | bash",
    "printf 'git checkout main -- src/x.py' | sh",
    "echo 'git checkout main -- src/x.py' | teamchatx reply m1",
    "echo 'git checkout main -- src/x.py' | teamchat-like reply m1",
    "printf 'git checkout main -- src/x.py' | env X=1 teamchat reply m1",
    "printf 'git checkout main -- src/x.py' | sudo teamchat reply m1",
    "printf 'git checkout main -- src/x.py' | /opt/bin/teamchat reply m1",
    "printf 'git checkout main -- src/x.py' | teamchat run x",
    "printf 'git checkout main -- src/x.py' | teamchat reply m1 | sh",
    "printf 'git checkout main -- src/x.py' | teamchat reply m1 > s.sh; sh s.sh",
    "git checkout main -- src/x.py && printf 'hi' | teamchat say ops",
    "printf 'hi' | teamchat say ops && git checkout main -- src/x.py",
    "bash -c 'printf \"git checkout main -- src/x.py\"' | sh",
]

_STASH_DENIES = [
    "printf 'git stash' | bash",
    "printf 'git stash' | sh",
    "echo 'git stash' | teamchatx reply m1",
    "printf 'git stash' | env X=1 teamchat reply m1",
    "printf 'git stash' | /opt/bin/teamchat reply m1",
    "printf 'git stash' | teamchat run x",
    "git stash && printf 'hi' | teamchat say ops",
    "printf 'hi' | teamchat say ops; git stash",
    "printf 'git stash' | tee s.sh; sh s.sh",
    "bash -c 'printf \"git stash\"' | sh",
]


class TestEverythingThatMayRunTheTextStillDenies:
    @pytest.mark.parametrize("command", _CHECKOUT_DENIES)
    def test_destructive_git_denies(self, command: str, repo: Path) -> None:
        assert not _allowed(DestructiveGitHandler(), command, repo)

    @pytest.mark.parametrize("command", _STASH_DENIES)
    def test_git_stash_denies(self, command: str, repo: Path) -> None:
        assert not _allowed(GitStashHandler(), command, repo)


class TestTheKeywordIsOptIn:
    """Only callers that pass ``message_receivers=True`` see the widening."""

    def test_default_keeps_the_printf_text(self) -> None:
        segments = command_position_argument_segments(_LIVE_486)
        assert any("git checkout" in segment for segment in segments)
        assert "git checkout" in command_position_view(_LIVE_486)
        assert any("git checkout" in segment for segment in command_position_segments(_LIVE_486))

    def test_opted_in_blanks_the_printf_text(self) -> None:
        segments = command_position_argument_segments(_LIVE_486, message_receivers=True)
        assert not any("git checkout" in segment for segment in segments)
        assert "git checkout" not in command_position_view(_LIVE_486, message_receivers=True)
        assert not any(
            "git checkout" in segment
            for segment in command_position_segments(_LIVE_486, message_receivers=True)
        )

    def test_opted_in_still_keeps_text_piped_to_a_shell(self) -> None:
        command = "printf 'git checkout main -- x' | teamchat say ops | sh"
        view = command_position_view(command, message_receivers=True)
        assert "git checkout" in view

    def test_opted_in_reaches_a_literal_shell_body(self) -> None:
        command = f"bash -c \"printf '%s' {_CHECKOUT} | teamchat say ops\""
        assert "git checkout" not in command_position_view(command, message_receivers=True)
        assert "git checkout" in command_position_view(command)
