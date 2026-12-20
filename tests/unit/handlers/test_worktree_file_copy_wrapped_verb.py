"""worktree_file_copy sees the copy verb behind a wrapper or an escape.

A copy is the same copy when a program that runs its arguments stands in front of
it (`env`, `nice`, `timeout`, `nohup`, `command`, `xargs`, ...) or when the verb is
spelt so the shell skips an alias (`\\cp`, `'cp'`). The threat model is an accident,
so the plausible wrappers come first.
"""

from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.worktree_file_copy import (
    WorktreeFileCopyHandler,
)


def _denied(command: str) -> bool:
    event: dict[str, Any] = {"tool_name": "Bash", "tool_input": {"command": command}}
    return WorktreeFileCopyHandler().matches(event)


_COPY = "cp untracked/worktrees/foo/src/x.py src/"

WRAPPED = [
    f"\\{_COPY}",
    "\\mv untracked/worktrees/foo/src/x.py src/x.py",
    f"'cp' {_COPY[3:]}",
    f'"cp" {_COPY[3:]}',
    f"env {_COPY}",
    f"env FOO=1 {_COPY}",
    f"env -i {_COPY}",
    f"nice {_COPY}",
    f"nice -n 5 {_COPY}",
    f"timeout 5 {_COPY}",
    f"timeout -s KILL 5 {_COPY}",
    f"timeout --signal=KILL 5s {_COPY}",
    f"nohup {_COPY}",
    f"command {_COPY}",
    f"exec {_COPY}",
    f"time {_COPY}",
    f"stdbuf -o0 {_COPY}",
    f"ionice -c3 {_COPY}",
    f"xargs {_COPY}",
    f"xargs -0 {_COPY}",
    "echo untracked/worktrees/foo/src/x.py | xargs -I{} cp {} src/",
    f"sudo env {_COPY}",
    f"nice timeout 5 {_COPY}",
    f"cd x && \\{_COPY}",
    # Combinations: a wrapper in front of xargs, an escape inside a shell body, a
    # wrapper option that takes a value.
    "find untracked/worktrees/foo/src -name x.py | nice xargs cp -t src/",
    "find untracked/worktrees/foo/src -name x.py | timeout 5 xargs cp -t src/",
    "find untracked/worktrees/foo/src -name x.py | \\xargs cp -t src/",
    "find untracked/worktrees/foo/src -name x.py | env xargs cp -t src/",
    "find untracked/worktrees/foo/src -name x.py | xargs -n 1 \\cp -t src/",
    "find untracked/worktrees/foo/src -name x.py | xargs env cp -t src/",
    "find untracked/worktrees/foo/src -name x.py | xargs nice cp -t src/",
    f"bash -c '\\{_COPY}'",
    f"bash -c 'env {_COPY}'",
    f"bash -c 'timeout 5 {_COPY}'",
    f"sudo -u root {_COPY}",
    f"command -p {_COPY}",
    f"env -u HOME {_COPY}",
    f"nice --adjustment=5 {_COPY}",
    f"timeout -k 2 5 {_COPY}",
    f"xargs -a list.txt {_COPY}",
    f"xargs -I % {_COPY}",
    f"exec -a name {_COPY}",
]


@pytest.mark.parametrize("command", WRAPPED)
def test_a_wrapped_or_escaped_copy_is_denied(command: str) -> None:
    assert _denied(command)


ORDINARY = [
    "env | grep untracked/worktrees/foo",
    "timeout 5 ls untracked/worktrees/foo/src/",
    "nice grep -rn cp untracked/worktrees/foo/src/",
    "command -v cp",
    "xargs echo untracked/worktrees/foo/src/x.py src/",
    "time ls src/",
    "\\ls untracked/worktrees/foo/src/",
]


@pytest.mark.parametrize("command", ORDINARY)
def test_a_wrapper_around_something_else_is_allowed(command: str) -> None:
    assert not _denied(command)
