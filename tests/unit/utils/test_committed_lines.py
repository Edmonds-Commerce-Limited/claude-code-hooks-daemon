"""Which lines of a text are not in the committed version of its file (GitHub #1076)."""

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.utils import committed_lines
from claude_code_hooks_daemon.utils.committed_lines import content_at_head, new_lines


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("a\nb\nc\n", "a\nb\nc\n", set()),
        ("a\nb\nc\n", "a\nx\nc\n", {1}),
        ("a\nb\nc\n", "a\nb\nx\nc\n", {2}),
        ("a\nb\nc\n", "a\nc\n", set()),
        ("", "a\nb\n", {0, 1}),
        # A line that moved past others, and a second copy of a line, are new.
        ("a\nb\nc\nd\n", "b\nc\nd\na\n", {3}),
        ("a\nb\n", "a\nb\na\n", {2}),
        ("a\nb\nc\nd\ne\n", "x\nb\nc\ny\ne\n", {0, 3}),
    ],
)
def test_the_new_lines(before: str, after: str, expected: set[int]) -> None:
    assert new_lines(before, after) == expected


def test_past_the_limit_every_changed_line_is_new(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(committed_lines, "MAX_COMPARED_LINES", 2)
    assert new_lines("a\nb\nc\nd\ne\n", "a\nx\nc\ny\ne\n") == {1, 2, 3}


def test_the_committed_text(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    (tmp_path / "sub").mkdir()
    file = tmp_path / "sub" / "a file.sh"
    file.write_text("one\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "x")
    file.write_text("two\n")
    assert content_at_head(file) == "one\n"
    file.unlink()
    assert content_at_head(file) == "one\n"


def test_there_is_none_without_a_commit(tmp_path: Path) -> None:
    file = tmp_path / "a.sh"
    file.write_text("one\n")
    assert content_at_head(tmp_path / "gone" / "a.sh") is None
    _git(tmp_path, "init", "-q")
    assert content_at_head(file) is None
