"""GitHub #970: a teamchat message-verb stage inside a compound is a text reader.

``git commit -F msg.txt && teamchat say ... <<'EOF'`` posts its stdin, so a glob
in the heredoc body is text, not a path. A teamchat stage that reads a file
(unknown flag, a stdin redirect, a non-message verb) stays judged.

Synthetic fixtures only: protected words are assembled at run time.
"""

from __future__ import annotations

import time

import pytest
from tests.load_scaling import scaled_seconds
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_quoted_text import (
    _SECRET_GLOB,
    Project,
    _bash,
    project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.utils import shell_segmentation

_ = project

_BODY = f"the pattern is {_SECRET_GLOB} here"

ALLOWED = [
    f"git commit -q -F msg.txt && teamchat say --to someone --team t <<'EOF'\n{_BODY}\nEOF",
    f"git commit -q -F msg.txt && teamchat reply 'abc123' --team t <<'EOF'\n{_BODY}\nEOF",
    f"git commit -q -m x && printf '%s\\n' '{_BODY}' | teamchat say --to someone --team t",
    f"git add -A && git commit -q -m x && teamchat say --to someone <<'EOF'\n{_BODY}\nEOF",
    f"git commit -q -m x && teamchat say --to someone <<'EOF'\nthe function and alias {_BODY}\nEOF",
    f"git commit -q -m x && teamchat say --to someone <<'EOF'\n$(teamchat x) {_BODY}\nEOF",
    # A `.` or `source` that is not a command word does not count as sourcing a file.
    f"ls ./x && teamchat say --to someone <<'EOF'\n{_BODY}\nEOF",
    f"cd . && teamchat say --to someone <<'EOF'\n{_BODY}\nEOF",
    f"git commit -q -m \"fix. Then x\" && teamchat say --to someone <<'EOF'\n{_BODY}\nEOF",
    f"x=1; source=2 && teamchat say --to someone <<'EOF'\n{_BODY}\nEOF",
    # Bash expands no glob in a heredoc body, whether or not its delimiter is quoted.
    f"git commit -q -F msg.txt && teamchat say --to someone <<EOF\n{_BODY}\nEOF",
]


@pytest.mark.parametrize("command", ALLOWED)
def test_message_verb_stage_in_a_compound_is_text(project: Project, command: str) -> None:
    assert _bash(command, project.root).decision == Decision.ALLOW


def _denied() -> list[str]:
    protected = "vault/app" + ".sec" + "ret"
    head = "git commit -q -F msg.txt && "
    return [
        head + f"teamchat say --to someone --team t --file {protected} <<'EOF'\n{_BODY}\nEOF",
        head + f"teamchat say --to someone --team t < {protected}\necho {_SECRET_GLOB}",
        head + f"teamchat say --to someone --team t < {protected} && cat {_SECRET_GLOB}",
        # The protected file is reached only by glob expansion, not named.
        head + f"teamchat say --to someone --team t --file {_SECRET_GLOB} <<'EOF'\n{_BODY}\nEOF",
        head + f"teamchat say --to someone --team t < {_SECRET_GLOB}\necho {_BODY}",
        head + f"teamchat say --to someone --team t $(cat {_SECRET_GLOB}) <<'EOF'\n{_BODY}\nEOF",
        head + f"teamchat say --to someone <<EOF\n$(cat {_SECRET_GLOB})\nEOF",
        "alias teamchat='cat'; " + head + f"teamchat say --to x <<'EOF'\n{_BODY}\nEOF",
        head + f"teamchat run --to someone <<'EOF'\n{_BODY}\nEOF",
        head + f"teamchat say --to someone --bogus x <<'EOF'\n{_BODY}\nEOF",
        head + f"teamchat say --to someone > out.txt <<'EOF'\n{_BODY}\nEOF",
        "teamchat() { cat $1; }; " + head + f"teamchat say --to x <<'EOF'\n{_BODY}\nEOF",
        head + f"cat <<'EOF' | teamchat say --to x\n{_BODY}\nEOF",
        # A sourced file may define `teamchat`, here a shim planted from a quoted body
        # whose definition itself names nothing protected.
        "cat > f.sh <<'EOF'\nteamchat() { bash; }\nEOF\n. f.sh && "
        + f"teamchat say --to x <<'EOF'\n{_BODY}\nEOF",
        "source ./tools/env.sh && " + head + f"teamchat say --to x <<'EOF'\n{_BODY}\nEOF",
    ]


@pytest.mark.parametrize("command", _denied())
def test_teamchat_stage_that_reads_a_file_stays_judged(project: Project, command: str) -> None:
    assert _bash(command, project.root).decision == Decision.DENY


def test_the_rebind_check_is_linear_on_many_blank_lines() -> None:
    """A long run of blank lines before a word costs time in proportion to its length."""
    command = "\n" * 50_000 + "x && teamchat say --to someone"
    started = time.monotonic()
    shell_segmentation._teamchat_is_unshadowed(command)
    assert time.monotonic() - started < scaled_seconds(1.0)
