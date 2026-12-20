"""`feeds_a_shell`: does a command pipe text into a shell, or pass it by a here-string?

The reading is a linear word scan. A regular expression with a repeated option group
followed by an optional path prefix was flagged by code scanning as able to backtrack
exponentially, so these rows pin the behaviour the scan has to keep.
"""

from __future__ import annotations

import time

import pytest

from claude_code_hooks_daemon.utils.gh_view_comments import feeds_a_shell
from tests.load_scaling import scaled_seconds


@pytest.mark.parametrize(
    "command",
    [
        "echo 'gh pr view 5' | bash",
        "echo x |bash",
        "echo x | sh",
        "echo x | zsh -s",
        "echo x | dash",
        "echo x | ksh",
        "echo x | fish",
        "echo x | /bin/bash",
        "echo x | /usr/local/bin/zsh",
        "echo x | sudo bash",
        "echo x | sudo -E -H bash",
        "echo x | doas -n sh",
        "echo x | sudo -n /bin/sh",
        "echo x |\n bash",
        "echo x |& bash",
        "echo x | sh;",
        "bash <<< 'gh pr view 5'",
        "bash -s <<< 'gh pr view 5'",
        "/bin/sh <<<x",
        "sudo -E bash <<< 'x'",
        "python3 <<< 'x'",
        "ssh host <<< 'x'",
        "echo a && bash <<< 'x'",
        "teamchat reply x <<< 'y'; bash <<< 'x'",
        "<<<'x' bash",
        # Review of #1013: receivers that run stdin cannot be listed, so only a short
        # allowlist of data receivers reads a here-string as data.
        "source /dev/stdin <<< 'gh issue view 12'",
        ". /dev/stdin <<< 'gh issue view 12'",
        "/usr/local/bin/bash5.2 <<< 'gh issue view 12'",
        "setsid bash <<< 'gh issue view 12'",
        "chroot / bash <<< 'gh issue view 12'",
        "busybox sh <<< 'gh issue view 12'",
        # Second review of #1013: git and gh run shell aliases with stdin inherited, and
        # sort can spill through a compress program, so none of them reads as data.
        "git -c alias.r='!sh' r <<< 'gh issue view 12'",
        "gh myshellalias <<< 'gh issue view 12'",
        "GH_PAGER=cat gh issue comment 5 --body-file - <<< 'see gh issue view 5'",
        "sort --compress-program=sh <<< 'gh issue view 12'",
        # Review of #974: a pipe stage, like a here-string, is data only for a listed
        # reader. A program the list does not name counts as running its input.
        "echo x | shellcheck -",
        "echo x | bashful",
        "echo x | sudoku",
        "echo x | xbash",
    ],
)
def test_text_fed_to_a_shell_is_recognised(command: str) -> None:
    assert feeds_a_shell(command) is True


@pytest.mark.parametrize(
    "command",
    [
        "gh pr view 5",
        "echo x | grep bash",
        "echo 'a | b'",
        # #974: `||` runs its right side on failure and pipes nothing into it, and `>|`
        # is a clobbering redirect; neither starts a pipe stage.
        "echo x || bash",
        "gh issue list --search 'gh issue view 5' || echo failed",
        "echo x >| out.txt",
        "echo bash",
        "echo x << EOF",
        "echo x | tee /tmp/sh.log",
        "",
        # #1013: a here-string is data for the command that receives it; only a shell or
        # an interpreter receiving it runs it.
        "cat <<<x",
        "teamchat reply x <<< 'see gh issue view 701 --json title. thanks'",
        'teamchat reply x <<< "see gh issue view 701 --json title. thanks"',
        "grep -c bash <<< 'x'",
        "echo a && teamchat say --to b <<< 'gh pr view 5'",
        "/usr/bin/cat <<< 'gh pr view 5'",
        "sudo cat <<< 'gh pr view 5'",
        # #974: the receiver is read past each wrapper's own flag grammar, so `-u` takes
        # its value and the receiver is `cat`.
        "sudo -u root cat <<< 'x'",
        "jq -r . <<< '{}'",
    ],
)
def test_other_commands_are_not(command: str) -> None:
    assert feeds_a_shell(command) is False


@pytest.mark.parametrize(
    "command",
    [
        "|sudo\t-" + "!\x00-" * 20000,
        "|sudo " + "-x " * 20000 + "!",
        "|sudo " + "-a/ " * 20000,
        "| " + "a/" * 20000 + "x",
        "|" * 20000,
    ],
)
def test_long_adversarial_input_is_read_in_linear_time(command: str) -> None:
    started = time.monotonic()
    feeds_a_shell(command)
    assert time.monotonic() - started < scaled_seconds(1.0)
