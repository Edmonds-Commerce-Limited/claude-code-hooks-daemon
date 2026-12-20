"""A quoted gh view piped into a shell is code, whatever wrapper runs the shell (#974).

`echo 'gh issue view 5' | bash` runs the view, so the comment guards judge it. The
same text piped into `sudo -u root bash`, `env bash`, `nice bash` or `timeout 5 bash`
runs it just the same: the wrapper only changes how the shell is started. A pipe stage
is read past its command wrappers (the shared :data:`COMMAND_WRAPPERS` table) and its
`NAME=value` words before its program is asked whether it is a shell.
"""

from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.gh_issue_comments import (
    GhIssueCommentsHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.gh_pr_comments import GhPrCommentsHandler
from claude_code_hooks_daemon.utils.gh_view_comments import feeds_a_shell

WRAPPED_SHELLS = [
    "sudo -u root bash",
    "sudo -E -u root bash",
    "sudo --user=root bash",
    "doas -u root sh",
    "env bash",
    "env FOO=1 sh",
    "env -i bash",
    "env -u HOME bash",
    "nice bash",
    "nice -n 5 bash",
    "timeout 5 bash",
    "timeout -s KILL 5 bash",
    "command bash",
    "nohup bash",
    "stdbuf -o0 bash",
    "sudo env bash",
    "nice timeout 5 /bin/sh",
    "FOO=1 bash",
    # Review of #974: runners no wrapper table lists. The program a stage reaches must be
    # a known data reader, or the stage runs its input (as #1013 made the here-string).
    "time sh",
    "setsid sh",
    "busybox sh",
    "chrt -f 10 sh",
    "taskset 1 sh",
    "strace sh",
    "unshare sh",
    "flock /tmp/l sh",
    "runuser -u root -- sh",
    "su -c sh",
    "xargs sh",
    "sudo -h host bash",
    "'bash'",
]

DATA_STAGES = [
    "grep view",
    "sudo -u root grep view",
    "env LC_ALL=C grep view",
    "timeout 5 jq .",
    "nice wc -l",
    "/usr/bin/tee out.txt",
    "'grep' view",
]


def _event(command: str) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}}


@pytest.mark.parametrize("shell", WRAPPED_SHELLS)
def test_a_pipe_into_a_wrapped_shell_feeds_a_shell(shell: str) -> None:
    assert feeds_a_shell(f"echo 'gh issue view 5' | {shell}")


@pytest.mark.parametrize("shell", WRAPPED_SHELLS)
@pytest.mark.parametrize(
    ("noun", "handler"),
    [("issue", GhIssueCommentsHandler()), ("pr", GhPrCommentsHandler())],
)
def test_both_comment_guards_judge_the_view_it_runs(shell: str, noun: str, handler: Any) -> None:
    assert handler.matches(_event(f"echo 'gh {noun} view 5' | {shell}"))


@pytest.mark.parametrize("stage", DATA_STAGES)
def test_a_wrapped_program_that_is_not_a_shell_reads_data(stage: str) -> None:
    assert not feeds_a_shell(f"echo 'gh issue view 5' | {stage}")
    assert not GhIssueCommentsHandler().matches(_event(f"echo 'gh issue view 5' | {stage}"))


def test_a_wrapper_that_wraps_nothing_runs_its_input() -> None:
    # `env` alone prints the environment and `sudo -u root` alone is a usage error; neither
    # reads stdin as data the way a listed reader does, so neither is excused.
    assert feeds_a_shell("echo 'gh issue view 5' | env")
    assert feeds_a_shell("echo 'gh issue view 5' | sudo -u root")


@pytest.mark.parametrize(
    "command",
    [
        "echo 'a | b'",
        "gh issue list --search 'gh issue view 5 | b'",
        'echo "gh issue view 5 | b"',
        "echo 'gh issue view 5' | grep 'x | y'",
    ],
)
def test_a_pipe_inside_quotes_is_not_a_stage(command: str) -> None:
    assert not feeds_a_shell(command)


def test_a_quoted_search_mentioning_a_pipe_is_still_text() -> None:
    command = "gh issue list --search 'gh issue view 5 | b'"
    assert not GhIssueCommentsHandler().matches(_event(command))


@pytest.mark.parametrize(
    ("command", "runs"),
    [
        ("env FOO=1 cat <<< 'gh issue view 5'", False),
        ("timeout 5 grep x <<< 'gh issue view 5'", False),
        ("nice bash <<< 'gh issue view 5'", True),
        ("time sh <<< 'gh issue view 5'", True),
    ],
)
def test_the_here_string_reads_its_receiver_past_the_same_wrappers(
    command: str, runs: bool
) -> None:
    assert feeds_a_shell(command) is runs


# Second review of #974: a command substituted into a reader's stage inherits the
# stage's stdin, so it runs the piped text. bash expands a substitution inside double
# quotes too; only single quotes make it literal.
SUBSTITUTING_STAGES = [
    "tee >(bash)",
    "tee >(sh) > /dev/null",
    "cat <(bash)",
    "grep -e x $(bash)",
    "grep x `bash`",
    'grep -e "$(bash)"',
]


@pytest.mark.parametrize("stage", SUBSTITUTING_STAGES)
def test_a_reader_stage_carrying_a_substitution_runs_its_input(stage: str) -> None:
    command = f"echo 'gh issue view 1' | {stage}"
    assert feeds_a_shell(command)
    assert GhIssueCommentsHandler().matches(_event(command))


@pytest.mark.parametrize(
    "command",
    ["cat <<< 'gh issue view 1' $(bash)", "grep x <<< 'gh issue view 1' `bash`"],
)
def test_a_here_string_receiver_carrying_a_substitution_runs_it(command: str) -> None:
    assert feeds_a_shell(command)


@pytest.mark.parametrize(
    "command",
    ["echo 'gh issue view 1' | grep -e '$(bash)'", "echo 'gh issue view 1' | grep '`x`'"],
)
def test_a_single_quoted_substitution_is_literal(command: str) -> None:
    assert not feeds_a_shell(command)
