"""chmod is judged on its MODE operand only (GitHub #791).

A later word that merely looks like a world-writable mode (a path holding
``2107``, a number in a chained command's message) is not a mode, so a safe
chmod is allowed. A world-writable mode is still refused wherever the options
put it, and a command that cannot be split into words is judged as before.
"""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.dangerous_permissions import (
    sets_world_writable,
)


@pytest.mark.parametrize(
    "command",
    [
        "chmod u+x,g+x untracked/scratch/x-2107/s.bash",
        "chmod 755 CLAUDE/Plan/00123-name-2107/script.bash",
        "chmod +x plans/0777/run.bash",
        "chmod 644 a-666 b-o+w",
        "chmod -R 755 dir-1777/",
        "sudo chmod 600 key-0002",
        "chmod --reference=ref-777 target",
        "chmod 755 run.bash && git commit -m 'bump 2107'",
    ],
    ids=[
        "issue-shape",
        "octal-safe-path-octal",
        "plus-x-path-octal",
        "later-words-symbolic-and-octal",
        "recursive-safe",
        "sudo-safe",
        "reference-has-no-mode",
        "chained-message",
    ],
)
def test_a_safe_mode_is_allowed_whatever_the_later_words_hold(command: str) -> None:
    assert not sets_world_writable(command)


@pytest.mark.parametrize(
    "command",
    [
        "chmod 777 f",
        "chmod -R 777 dir",
        "chmod -v -R 0777 dir",
        "chmod --recursive a+w dir",
        "chmod -- 666 f",
        "chmod u+x,o+w f",
        "chmod '777' f",
        'chmod "a+rwx" f',
        "sudo chmod 1777 /srv/drop",
        "find . -type f -exec chmod 666 {} +",
        "xargs chmod o+w",
        "chmod 755 a && chmod 777 b",
    ],
    ids=[
        "octal",
        "recursive",
        "flags-then-octal",
        "long-flag-symbolic",
        "end-of-options",
        "second-clause",
        "single-quoted",
        "double-quoted",
        "sudo-sticky",
        "find-exec",
        "xargs",
        "second-command",
    ],
)
def test_a_world_writable_mode_is_still_refused(command: str) -> None:
    assert sets_world_writable(command)


def test_a_command_that_cannot_be_split_is_judged_as_before() -> None:
    """An unbalanced quote leaves no reliable operand: the whole segment is judged."""
    assert sets_world_writable("chmod 755 'x-2107")
    assert not sets_world_writable("chmod 755 'plain")
