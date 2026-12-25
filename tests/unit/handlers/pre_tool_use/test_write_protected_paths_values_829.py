"""write_protected_paths: a value that is no file name is not judged as one (GitHub #829, #720).

``composer require 'ext-dom:*'`` was refused: the word was split at its colon and the star left
over covers every file. The shell expands nothing in quotes, and no program reads a version
constraint as "every file here". ``pytest --cov=src`` was refused for a protected file below
``src``, although the option only names what is measured.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
    WriteProtectedPathsHandler,
)
from claude_code_hooks_daemon.handlers.registry import apply_handler_options


@pytest.fixture
def guard(tmp_path: Path) -> WriteProtectedPathsHandler:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "kept.py").write_text("x\n")
    handler = WriteProtectedPathsHandler(project_root=tmp_path)
    apply_handler_options(handler, {"paths": ["docs/**/*-runs/**", "src/kept.py", "kept.txt"]})
    return handler


def _refused(guard: WriteProtectedPathsHandler, root: Path, command: str) -> bool:
    return guard.matches(
        {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(root)}
    )


@pytest.mark.parametrize(
    "command",
    [
        "composer require --dev 'ext-dom:*' --no-install",
        'composer require "ext-dom:*"',
        "composer require ext-dom:\\*",
        "python3 -c 'print(1)' 'ext-dom:*'",
        "npm install --save 'left-pad@npm:*'",
        "tool --match='*'",
        "pytest tests --cov=src --cov-report=json:out.json",
        "pytest tests --cov src",
        "python3 -m pytest tests --cov=src/kept.py",
    ],
)
def test_a_value_that_names_no_file_to_write_is_allowed(
    guard: WriteProtectedPathsHandler, tmp_path: Path, command: str
) -> None:
    assert not _refused(guard, tmp_path, command)


@pytest.mark.parametrize(
    "command",
    [
        "tool ext-dom:*",
        "tool --match=*",
        "tool '*'",
        "tool 'x:kept.*'",
        "tool '--out=src/*'",
        "tool 'x:src/*'",
        "tool x:kept.txt",
        "rm -rf src",
        "pytest tests --cov-report=json:src/kept.py",
        "pytest tests --cov=src --junitxml=src/kept.py",
        "pytest tests --cov=src > src/kept.py",
    ],
)
def test_what_may_reach_a_protected_file_stays_refused(
    guard: WriteProtectedPathsHandler, tmp_path: Path, command: str
) -> None:
    assert _refused(guard, tmp_path, command)
