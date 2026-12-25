"""A quoted search pattern is no path for the content-channel guard (GitHub #1055).

The daemon runs with ``/`` as its working directory, so a pattern read as a relative
wildcard was expanded there and led into the process's own ``/proc`` view, which no
guard places. The cases therefore run from ``/``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.flaggable_content_channel_guard import (
    FlaggableContentChannelGuardHandler,
)

_FLAGGED = "tests/fixtures/flagged-dir"
_PATTERN = r"(in|to) .?.?(a/b|\{(P\.)?S\})/?[^t]"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / _FLAGGED).mkdir(parents=True)
    (tmp_path / "src").mkdir()
    monkeypatch.chdir("/")
    return tmp_path


def _found(project: Path, command: str) -> tuple[str, str, str | None] | None:
    guard = FlaggableContentChannelGuardHandler()
    guard._flaggable_path_globs = [f"{_FLAGGED}/**"]
    assert guard._effective_globs() == [f"{_FLAGGED}/**"]
    return guard._matched_reason(
        {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(project)}
    )


@pytest.mark.parametrize("quote", ['"', "'"])
@pytest.mark.parametrize("ref", ["", "origin/main "])
def test_a_quoted_pattern_that_looks_like_a_wildcard_is_allowed(
    project: Path, quote: str, ref: str
) -> None:
    assert _found(project, f"git grep -nE {quote}{_PATTERN}{quote} {ref}-- src") is None


def test_the_same_search_over_the_flagged_folder_is_refused(project: Path) -> None:
    found = _found(project, f"git grep -nE '{_PATTERN}' -- {_FLAGGED}")
    assert found is not None
    assert found[1] == f"{_FLAGGED}/**"
