"""An unquoted heredoc that expands nothing is its quoted form (GitHub #842)."""

import subprocess

import pytest

from claude_code_hooks_daemon.constants import Timeout
from claude_code_hooks_daemon.utils.plain_heredoc_text import (
    with_kept_heredocs_as_values,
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


_KEPT_IN_A_VARIABLE = [
    ("x=$(cat <<'EOF'\na * b\nEOF\n)\necho \"$x\"", "x='a * b'\necho \"$x\""),
    ('x="$(cat <<\'EOF\'\na * b\n\nEOF\n)"; echo "$x"', "x='a * b'; echo \"$x\""),
    (
        "cd /tmp && x=$(cat <<'E'\nit's\nE\n) && echo \"$x\"",
        "cd /tmp && x=$'it\\'s' && echo \"$x\"",
    ),
    ("a=$(cat <<'E'\n1\nE\n)\nb=$(cat <<'E'\n2\nE\n)\necho $a$b", "a='1'\nb='2'\necho $a$b"),
    ("export x=$(cat <<'E'\n$HOME\nE\n)\necho \"$x\"", "export x='$HOME'\necho \"$x\""),
    ("x=$(cat <<'E'\nE\n)\necho \"[$x]\"", "x=''\necho \"[$x]\""),
]


@pytest.mark.parametrize(("command", "expected"), _KEPT_IN_A_VARIABLE)
def test_a_text_kept_in_a_variable_is_read_as_a_quoted_value(command: str, expected: str) -> None:
    assert with_kept_heredocs_as_values(command) == expected


@pytest.mark.parametrize(("command", "expected"), _KEPT_IN_A_VARIABLE)
def test_bash_keeps_the_same_value_for_both(command: str, expected: str) -> None:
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


@pytest.mark.parametrize(
    "command",
    [
        "x=$(cat <<EOF\n$y\nEOF\n)",
        "x=$(cat <<-'EOF'\n\ta\n\tEOF\n)",
        "x=$(cat <<'EOF' | bash\na\nEOF\n)",
        "x=$(cat - f <<'EOF'\na\nEOF\n)",
        "x=$(bash <<'EOF'\na\nEOF\n)",
        "x=$(cat <<'EOF'\na\nEOF\ncat f)",
        "x=$(cat <<'EOF'\na\nEOF\n)$y",
        "x=\"$(cat <<'EOF'\na\nEOF\n)",
        # The assignment stands inside another text, behind a comment or in a list.
        "bash -c \"\nx=$(cat <<'EOF'\na\nEOF\n)\n\"",
        "# it\nx=$(cat <<'EOF'\na\nEOF\n)",
        "a=(\nx=$(cat <<'EOF'\na\nEOF\n)\n)",
        "cat() { ls; }\nx=$(cat <<'EOF'\na\nEOF\n)",
        "echo x=$(cat <<'EOF'\na\nEOF\n)",
        "echo no heredoc",
    ],
)
def test_any_other_kept_text_is_left_as_written(command: str) -> None:
    assert with_kept_heredocs_as_values(command) == command
