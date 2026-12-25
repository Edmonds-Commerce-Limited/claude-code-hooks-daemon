"""A command in a shell body gets the verdict it gets at top level (GitHub #1090)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)
from claude_code_hooks_daemon.utils.shell_segmentation import resolve_shell_word

_HELD = "notes/topic-opus-security-DETAIL.md"


def _single(text: str) -> str:
    return "'" + text.replace("'", "'\\''") + "'"


_BODIES: dict[str, Callable[[str], str]] = {
    "bash -c": lambda text: f"bash -c {_single(text)}",
    "double quotes": lambda text: f'bash -c "{text}"',
    "bash -lc": lambda text: f"bash -lc {_single(text)}",
    "options first": lambda text: f"bash -euo pipefail -c {_single(text)}",
    "prelude": lambda text: f"bash -c {_single('set -euo pipefail; ' + text)}",
    "timeout": lambda text: f"timeout 5 bash -c {_single(text)}",
    "eval": lambda text: f"eval {_single(text)}",
    "two deep": lambda text: f"sh -c {_single('bash -c ' + _single(text))}",
}


def _denied(command: str, cwd: Path) -> bool:
    event: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    return QuarantineArtefactReadGuardHandler().handle(event).decision == Decision.DENY


@pytest.mark.parametrize("body", _BODIES.values(), ids=_BODIES.keys())
class TestShellBody:
    @pytest.mark.parametrize(
        "command",
        [
            f"rm {_HELD}",
            f"ls -l {_HELD}",
            f"git add {_HELD}",
            f"echo hi > {_HELD}",
            f"mkdir -p notes && touch {_HELD}",
        ],
    )
    def test_a_command_that_only_names_the_file_passes(
        self, body: Callable[[str], str], command: str, tmp_path: Path
    ) -> None:
        assert not _denied(command, tmp_path)
        assert not _denied(body(command), tmp_path)

    @pytest.mark.parametrize(
        "command",
        [
            f"cat {_HELD}",
            f"rm x; cat {_HELD}",
            f"ls {_HELD} | xargs cat",
            f"cat < {_HELD}",
            f"git add -p {_HELD}",
        ],
    )
    def test_a_command_that_reads_it_is_denied(
        self, body: Callable[[str], str], command: str, tmp_path: Path
    ) -> None:
        assert _denied(command, tmp_path)
        assert _denied(body(command), tmp_path)


class TestWhatABodyHides:
    @pytest.mark.parametrize(
        "command",
        [
            f"bash -c 'f={_HELD}; cat $f'",
            f"bash -c 'f={_HELD}; cat \"$f\"'",
            f"sh -c \"bash -c 'f={_HELD}; cat \\$f'\"",
            f"f={_HELD}; export f; bash -c 'cat $f'",
            f"f={_HELD} bash -c 'cat $f'",
            f"bash -c 'cat \"$1\"' _ {_HELD}",
            f"bash -c 'ls {_HELD}' | xargs cat",
            f"cat $(bash -c 'ls {_HELD}')",
        ],
    )
    def test_a_read_that_needs_more_than_the_body_is_denied(
        self, command: str, tmp_path: Path
    ) -> None:
        assert _denied(command, tmp_path)

    def test_the_quoting_helper_is_exact(self) -> None:
        text = "bash -c 'rm x'"
        assert resolve_shell_word(_single(text)) == text
