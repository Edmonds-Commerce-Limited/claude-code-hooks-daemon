"""A folder the daemon's user may not look into is still judged as it is written.

Its ``lstat`` fails with EACCES, so nobody can tell where a link in it leads. That is a doubt
about links, not about the path: what the command says beside it, and the path itself, stay
judged. The closed folder is simulated, since root may look everywhere.
"""

import errno
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_not_judged_1075 import _said
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_option_values import (
    _PROTECTED,
    _SUFFIX,
    project,
)

from claude_code_hooks_daemon.core import Decision

__all__ = ["project"]

_CLOSED = "/srv/closed/inner"


@pytest.fixture(autouse=True)
def closed(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    real = os.lstat

    def lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if os.fspath(path).startswith(_CLOSED):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), path)
        return real(path, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(os, "lstat", lstat)
        yield


@pytest.mark.parametrize(
    "command",
    [
        f"grep -r . --include=* {_CLOSED}",
        f"grep -r . --include=*.{_SUFFIX}* {_CLOSED}",
        f"sudo grep -r . --include=* {_CLOSED}",
        f"cat {_CLOSED}/{_PROTECTED}",
        f"cat {_CLOSED}/note.md {_PROTECTED}",
        f"cat {_PROTECTED} {_CLOSED}/note.md",
        f"cat {_CLOSED}/note.md; cat *",
        f"cat {_CLOSED}/note.md * ",
        f"grep -r x {_CLOSED} .",
        f"grep -r x . {_CLOSED}",
    ],
)
def test_what_is_written_beside_a_closed_folder_is_refused(project: Path, command: str) -> None:
    decision, said = _said(command, project)
    assert decision is Decision.DENY, said


@pytest.mark.parametrize(
    "command",
    [f"cat {_CLOSED}/note.md", f"ls {_CLOSED}", f"grep x {_CLOSED}/note.md sub/plain.txt"],
)
def test_a_plain_use_of_it_warns(project: Path, command: str) -> None:
    decision, said = _said(command, project)
    assert decision is Decision.ALLOW, said
    assert "EACCES" in said
