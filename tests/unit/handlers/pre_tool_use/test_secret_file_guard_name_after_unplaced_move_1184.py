"""A bare protected name read after a directory change the guard cannot place (#1184).

The file lies beside the project, so it is not in the index, and the reader is not on
the list of commands known to open files. A change inside a ``function`` is followed like
any other. After a change nobody can place, the guard says the word was not judged.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import protected_file_index

# Assembled so this file never spells a protected name itself.
_SUFFIX = "sec" + "ret"
_NAME = f"app.{_SUFFIX}"
_KEY = f"vpn.{_SUFFIX}s"


@pytest.fixture()
def project(tmp_path: Path) -> Iterator[Path]:
    """A project with scripts, and a folder beside it that holds a protected file."""
    root = tmp_path / "project"
    (root / "conf").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / _NAME).write_bytes(b"not-a-real-secret\n")
    (root / "go.sh").write_text(f"cd {outside}\n", encoding="utf-8")
    (root / "stay.sh").write_text("NAME=value\necho ready\n", encoding="utf-8")
    protected_file_index.reset_index_cache()
    with patch.object(guard_module, "resolve_project_root", return_value=str(root)):
        index_project(root, SecretFileGuardHandler()._patterns())
        yield root
    protected_file_index.reset_index_cache()


def _judge(root: Path, command: str) -> GatingResult | None:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command.replace("OUT", str(root.parent / "outside"))},
        "cwd": str(root),
    }
    handler = SecretFileGuardHandler()
    return handler.handle(hook_input) if handler.matches(hook_input) else None


class TestAMoveInAFunctionIsFollowed:
    @pytest.mark.parametrize(
        "command",
        [
            f"function f {{ cd OUT; }}; f; pr {_NAME}",
            f"function f {{\n  cd OUT\n}}\nf\npr {_NAME}",
            f"function f() {{ cd OUT; }}; f; pr {_NAME}",
            f"f() {{ cd OUT; }}; f; pr {_NAME}",
            f"true && function f {{ pushd OUT; }}; f; pr {_NAME}",
        ],
    )
    def test_the_name_is_refused(self, project: Path, command: str) -> None:
        result = _judge(project, command)
        assert result is not None
        assert result.decision == Decision.DENY


class TestAMoveNobodyCanPlaceIsNamed:
    @pytest.mark.parametrize(
        "command",
        [
            f'cd "$(echo OUT)" && pr {_NAME}',
            f"cd `echo OUT` && pr {_NAME}",
            f'cd "$SOMEWHERE" && pr {_NAME}',
            f'cd "$(echo OUT)" && pr "{_NAME}"',
            f'cd "$(echo OUT)"; sudo pr -n {_NAME}',
            f'pushd "$(echo OUT)"\npr {_NAME}',
            f"source go.sh; pr {_NAME}",
            f"source ./go.sh && pr {_NAME}",
            f". ./go.sh; pr {_NAME}",
        ],
    )
    def test_the_call_passes_with_a_note_naming_the_word(self, project: Path, command: str) -> None:
        result = _judge(project, command)
        assert result is not None
        assert result.decision == Decision.ALLOW
        assert _NAME in "\n".join(result.context)


class TestTheNoteOnANewScriptComesFirst:
    @pytest.mark.parametrize(
        "command",
        [
            f'cd "$(echo OUT)" && pr {_NAME}; bash rd.sh',
            f'bash rd.sh; cd "$(echo OUT)" && pr {_NAME}',
            f'cd "$(echo OUT)" && pr {_NAME} && ./rd.sh',
            f"source go.sh; pr {_NAME}; source rd.sh",
        ],
    )
    def test_it_is_the_one_shown(self, project: Path, command: str) -> None:
        (project / "rd.sh").write_text(f"#!/bin/sh\ncat conf/key.{_SUFFIX}\n", encoding="utf-8")
        result = _judge(project, command)
        assert result is not None
        assert result.decision == Decision.ALLOW
        assert "whether `rd.sh` should run" in "\n".join(result.context).replace("./rd", "rd")


class TestOrdinaryCommandsGetNoNote:
    @pytest.mark.parametrize(
        "command",
        [
            f"nmcli connection modify office {_KEY} x",
            f"cd conf && nmcli connection modify office {_KEY} x",
            f'nmcli connection modify office {_KEY} x && cd "$(echo OUT)"',
            f'cd "$(git rev-parse --show-toplevel)" && nmcli connection modify office {_KEY} x',
            f'cd "$(echo OUT)" && echo {_KEY}',
            f'cd "$(echo OUT)" && nmcli connection show office | grep {_KEY}',
            f'cd "$(echo OUT)" && git config remote.origin.{_SUFFIX}s value',
            f"cd \"$(echo OUT)\" && notify 'set {_KEY} first'",
            f"cd \"$(echo OUT)\" && tee note.txt <<'EOF'\nthe key {_KEY} is set\nEOF",
            f"source stay.sh; nmcli connection modify office {_KEY} x",
            f"bash go.sh; nmcli connection modify office {_KEY} x",
        ],
    )
    def test_nothing_is_said_of_the_word(self, project: Path, command: str) -> None:
        result = _judge(project, command)
        if result is not None:
            # `grep` and `git` after such a move have a note of their own, about links.
            assert result.decision == Decision.ALLOW
            assert "whether `" not in "\n".join(result.context)
