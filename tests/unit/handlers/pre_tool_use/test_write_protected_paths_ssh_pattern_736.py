"""write_protected_paths: a quoted pattern in the command line given to ssh (GitHub #736).

``ssh h 'grep -o "[0-9]+" f'`` was refused inside a protected tree: the whole command line was
read as one file name with a wildcard in it. The words of the line are judged one by one, and
one in quotes of its own is text to the shell on the other host.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)
from claude_code_hooks_daemon.handlers.registry import apply_handler_options


@pytest.fixture
def inside(tmp_path: Path) -> Path:
    """The folder that holds the protected ``x-runs``."""
    folder = tmp_path / "docs" / "a"
    (folder / "x-runs").mkdir(parents=True)
    (folder / "x-runs" / "a").write_text("x\n")
    return folder


def _refused(inside: Path, command: str) -> bool:
    guard = WriteProtectedPathsHandler(project_root=inside.parents[1])
    apply_handler_options(guard, {"paths": ["docs/**/*-runs/**"]})
    return guard.matches(
        {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(inside)}
    )


@pytest.mark.parametrize(
    "command",
    [
        "ssh h 'grep -o -E \"CVE-2026-[0-9]+\" f'",
        "ssh -p 22 u@h \"grep -c '[a-z]*' f | wc -l\"",
        "ssh h \"grep '^a [0-9]*$' f; grep 'x*' g\"",
    ],
)
def test_a_pattern_in_quotes_of_its_own_names_nothing(inside: Path, command: str) -> None:
    assert not _refused(inside, command)


@pytest.mark.parametrize(
    "command",
    [
        "ssh h 'rm kit/record.toml'",
        "ssh h 'rm kit/*'",
        "ssh h \"grep 'x*' log; rm kit/record.toml\"",
        "ssh h \"rm 'kit/record.toml' '*'\"",
    ],
)
def test_no_word_is_judged_more_strictly_than_the_line(tmp_path: Path, command: str) -> None:
    (tmp_path / "kit").mkdir()
    (tmp_path / "kit" / "record.toml").write_text("x\n")
    guard = WriteProtectedPathsHandler(project_root=tmp_path)
    apply_handler_options(guard, {"paths": ["kit/record.toml"]})
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(tmp_path)}
    assert not guard.matches(event)


@pytest.mark.parametrize(
    "command",
    [
        "ssh h 'rm *'",
        "ssh h 'ls x-r*'",
        "ssh h 'grep \"[0-9]\" f; rm x-r*/a'",
        "ssh h 'grep \"[0-9]\" f; rm x-runs/a'",
        "ssh h 'grep \"[0-9]\" f >x-r*'",
        'ssh h \'grep "[0-9]" "x-runs/a"\'',
        "ssh h 'grep \"[0-9] x-r*'",
        "ssh -o ProxyCommand='grep \"[0-9]\" x-r*/a' h",
        "ssh h '\"[0-9]\"'",
        "ssh h 'grep \"[0-9]\" f' > x-runs/a",
        "ssh h \"grep '[0-9]' $(rm x-runs/a)\"",
        "tool 'grep \"[0-9]\" f'",
    ],
)
def test_every_other_word_is_judged_as_before(inside: Path, command: str) -> None:
    assert _refused(inside, command)
