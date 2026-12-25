"""An unquoted heredoc that expands nothing is its quoted form (GitHub #842)."""

import subprocess

import pytest

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.utils.plain_heredoc_text import (
    with_plain_heredocs_quoted,
    with_stored_heredocs_quoted,
)

_REWRITTEN = [
    ("cat <<EOF\na *.md b\nEOF", "cat <<'EOF'\na *.md b\nEOF"),
    ("cat << EOF\na\nEOF\necho x", "cat << 'EOF'\na\nEOF\necho x"),
    ("cat <<-EOF\n\ta\n\tEOF", "cat <<-'EOF'\n\ta\n\tEOF"),
    ('cat <<EOF\ncase "\\$1" in x*) ;; esac\nEOF', "cat <<'EOF'\ncase \"$1\" in x*) ;; esac\nEOF"),
    ("cat <<EOF\n\\`a\\` \\\\ \\n\nEOF", "cat <<'EOF'\n`a` \\ \\n\nEOF"),
    ("cat <<EOF\nends in $\nEOF", "cat <<'EOF'\nends in $\nEOF"),
    ("cat <<EOF\nEOF", "cat <<'EOF'\nEOF"),
    ("cat <<A; cat <<B\na\nA\nb\nB", "cat <<'A'; cat <<'B'\na\nA\nb\nB"),
    ("cat <<A; cat <<B\n$x\nA\nb\nB", "cat <<A; cat <<'B'\n$x\nA\nb\nB"),
    ('echo "$(cat <<EOF\na\nEOF\n)"', "echo \"$(cat <<'EOF'\na\nEOF\n)\""),
]

_KEPT = [
    "cat <<EOF\n$(cat x)\nEOF",
    "cat <<EOF\n`cat x`\nEOF",
    "cat <<EOF\n$x\nEOF",
    "cat <<EOF\n${x}\nEOF",
    "cat <<EOF\n$((1 * 2))\nEOF",
    "cat <<EOF\n\\\\$(cat x)\nEOF",
    # A joined line changes the words.
    "cat <<EOF\na\\\nb\nEOF",
    "cat <<EOF\na\n",
    "cat <<'EOF'\na\nEOF",
    # Text in backticks loses a level of backslashes first.
    "echo `cat <<EOF\n\\$x\nEOF\n`",
    # The quotes would end the text they stand in.
    "bash -c 'cat <<EOF\na\nEOF'",
    "echo no heredoc",
]


@pytest.mark.parametrize(("command", "expected"), _REWRITTEN)
def test_a_heredoc_that_expands_nothing_gets_a_quoted_delimiter(
    command: str, expected: str
) -> None:
    assert with_plain_heredocs_quoted(command) == expected


@pytest.mark.parametrize(("command", "expected"), _REWRITTEN)
def test_bash_prints_the_same_for_both(command: str, expected: str) -> None:
    printed = [
        subprocess.run(
            ["bash", "-c", text],
            capture_output=True,
            check=True,
            timeout=Timeout.REQUEST_DEFAULT,
            text=True,
        ).stdout
        for text in (command, expected)
    ]
    assert printed[0] == printed[1]


@pytest.mark.parametrize("command", _KEPT)
def test_any_other_heredoc_is_kept_as_written(command: str) -> None:
    assert with_plain_heredocs_quoted(command) == command


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ('cat > b <<EOF\n"\\$*" $x\nEOF', "cat > b <<'EOF'\n\"$*\" $x\nEOF"),
        ("cat <<EOF\n${x} \\$1 *.md\nEOF", "cat <<'EOF'\n${x} $1 *.md\nEOF"),
        ("cat > a <<A\n$x\nA\nbash <<B\n$x\nB", "cat > a <<'A'\n$x\nA\nbash <<B\n$x\nB"),
    ],
)
def test_a_stored_body_that_fills_in_a_variable_is_read_as_its_text(
    command: str, expected: str
) -> None:
    assert with_stored_heredocs_quoted(command) == expected


@pytest.mark.parametrize(
    "command",
    [
        "bash <<EOF\n$x\nEOF",
        "cat <<EOF | bash\n$x\nEOF",
        "cat <<EOF\n$x $(cat y)\nEOF",
        "cat <<EOF\n$x `cat y`\nEOF",
        "cat <<EOF\n${x:-*}\nEOF",
        "cat <<EOF\n$((x * 2))\nEOF",
        "$(cat <<EOF\n$x\nEOF\n)",
        "echo no heredoc",
    ],
)
def test_a_body_that_runs_or_expands_more_is_kept(command: str) -> None:
    assert with_stored_heredocs_quoted(command) == command
