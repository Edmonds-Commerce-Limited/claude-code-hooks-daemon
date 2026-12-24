"""Every "not judged" warning is written to the log with what it says (GitHub #1075).

A doubt that comes up often can then be found in the daemon log. A term of the secret word
list reaches neither the warning nor the log.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.pre_tool_use.test_secret_file_guard_certain_roots import project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import (
    quarantine_artefact_read_guard,
    secret_file_guard,
)
from claude_code_hooks_daemon.utils import secret_redaction as sr

_ = project

_TERM = "quokka-" + "fixture-term"

#: One command for each route a warning can take.
_WARNED = {
    "missing-script-on-stdin": "bash -s < c/nothere.sh",
    "unknown-cd-then-search": "cd $UNK && grep -R foo x",
    "previous-directory-then-search": "cd src && cd - && grep -R foo x",
    "unknown-root": 'grep -R foo "$UNK"',
    "unknown-script-text": 'bash -c "$UNK"',
    "unknown-work-tree": 'git -C "$UNK" grep foo',
    "unknown-link": 'ln -s "$UNK" l1 && cat l1/n.md',
}


def _warning(handler: Any, command: str, root: Path) -> str:
    """The warning ``handler`` gives on one Bash command."""
    hook_input = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(root)}
    assert handler.matches(hook_input), "no warning was given"
    result = handler.handle(hook_input)
    assert result.decision == Decision.ALLOW, result.reason
    return "\n".join(result.context)


@pytest.fixture
def term_listed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A secret word list holding one term, found as the daemon finds the real one."""
    path = tmp_path / ("block-words." + "secret")
    path.write_text(f"{_TERM}\n")
    monkeypatch.setattr(sr, "_resolve_active_path", lambda: path)
    sr.reset_terms_cache()


@pytest.mark.parametrize("name", _WARNED)
def test_the_secret_guard_logs_what_its_warning_says(
    project: Path, caplog: pytest.LogCaptureFixture, name: str
) -> None:
    handler = secret_file_guard.SecretFileGuardHandler()

    with caplog.at_level(logging.INFO, logger=secret_file_guard.__name__):
        said = _warning(handler, _WARNED[name], project)

    not_judged = said.partition("Not judged: ")[2].removesuffix(".")
    assert not_judged
    assert f"secret_file_guard: not judged: {not_judged}" in caplog.messages


def test_the_quarantine_guard_logs_what_its_warning_says(
    project: Path, caplog: pytest.LogCaptureFixture
) -> None:
    handler = quarantine_artefact_read_guard.QuarantineArtefactReadGuardHandler()

    with caplog.at_level(logging.INFO, logger=quarantine_artefact_read_guard.__name__):
        said = _warning(handler, 'grep -R foo "$UNK"', project)

    not_judged = said.partition("Not judged: ")[2].removesuffix(".")
    assert not_judged
    assert f"quarantine_artefact_read_guard: not judged: {not_judged}" in caplog.messages


@pytest.mark.usefixtures("term_listed")
@pytest.mark.parametrize(
    "guard",
    [
        secret_file_guard.SecretFileGuardHandler,
        quarantine_artefact_read_guard.QuarantineArtefactReadGuardHandler,
    ],
)
def test_a_secret_term_reaches_neither_the_warning_nor_the_log(
    project: Path, caplog: pytest.LogCaptureFixture, guard: Any
) -> None:
    with caplog.at_level(logging.DEBUG):
        said = _warning(guard(), f'grep -R foo "$UNK/{_TERM}"', project)

    assert sr.REDACTED_PLACEHOLDER in said
    assert _TERM not in said
    assert _TERM not in caplog.text
