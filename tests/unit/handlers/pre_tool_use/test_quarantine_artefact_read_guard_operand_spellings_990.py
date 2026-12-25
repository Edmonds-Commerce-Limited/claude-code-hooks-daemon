"""How a program run's words are spelled, and where the shell stands, decide the verdict (GitHub #990)."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard import (
    _fresh_index_cache,
    _hook_input,
    _host_independent_deadlines,
    _reset_disclosure_tracker,
    handler,
)
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard_program_runs import (
    project,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)

_ = (_fresh_index_cache, _host_independent_deadlines, _reset_disclosure_tracker, handler, project)

_PLAN = "CLAUDE/Plan/00001-topic"
_FILE = f"{_PLAN}/topic-opus-security-DETAIL.md"
_WARNED = "warned"
_SILENT = "silent"
_DENIED = "denied"


def _verdict(guard: QuarantineArtefactReadGuardHandler, command: str, cwd: Path) -> str:
    event = {**_hook_input("Bash", {"command": command}), "cwd": str(cwd)}
    if not guard.matches(event):
        return _SILENT
    result = guard.handle(event)
    if result.decision == Decision.DENY:
        return _DENIED
    assert "internal error" not in "".join(result.context)
    return _WARNED if result.context else _SILENT


CASES = {
    # An escape in the shell's own quoting is fixed text, and it names the folder or the file.
    "escaped-folder": (r"bash scan.sh $'CLAUDE/Plan/00001\x2dtopic'", _WARNED),
    "escaped-file": (
        r"bash scan.sh $'CLAUDE/Plan/00001-topic/topic\x2dopus-security-DETAIL.md'",
        _DENIED,
    ),
    "escaped-file-read": (
        r"cat $'CLAUDE/Plan/00001-topic/topic\x2dopus-security-DETAIL.md'",
        _DENIED,
    ),
    "translated-file": (f'cat $"{_FILE}"', _DENIED),
    # A here-string is text on standard input.
    "here-string-variable": ('bash scan.sh clean <<< "$S"', _SILENT),
    "here-string-folder": (f"bash scan.sh clean <<< {_PLAN}", _SILENT),
    "here-string-attached": ('bash scan.sh clean <<<"$S"', _SILENT),
    "here-string-on-a-descriptor": ('bash scan.sh clean 3<<< "$S"', _SILENT),
    "here-string-before-the-folder": (f'bash scan.sh <<< "$S" {_PLAN}', _WARNED),
    "here-string-is-the-script": ('bash <<< "$S"', _WARNED),
    "here-string-script-reads-the-file": (f"bash <<< 'cat {_FILE}'", _DENIED),
    # Nobody knows where the script starts. Only a word that can name such a folder counts.
    "other-word-after-unplaced-cd": ('cd "$X" && python3 manage.py migrate', _SILENT),
    "clean-folder-after-unplaced-cd": ('cd "$X" && bash scan.sh clean', _SILENT),
    "deeper-folder-after-unplaced-cd": ('cd "$X" && bash scan.sh ../Plan/00001-topic', _WARNED),
    "whole-folder-after-unplaced-cd": ('cd "$X" && bash scan.sh .', _WARNED),
    "placed-cd": ("cd clean && bash scan.sh Plan", _SILENT),
    "folder-after-unplaced-cd": ('cd "$X" && bash scan.sh Plan', _WARNED),
    "folder-after-unplaced-cd-python": ('cd "$X" && python3 scan.py Plan', _WARNED),
    # A target only takes output.
    "clobber": (f"bash scan.sh clean >| {_PLAN}/out.txt", _SILENT),
    "clobber-after-folder": (f"bash scan.sh {_PLAN} >| out.txt", _WARNED),
    "read-write": (f"bash scan.sh clean <> {_FILE}", _DENIED),
    "heredoc": (f"bash scan.sh clean <<'EOF'\n{_PLAN}\nEOF", _SILENT),
    "process-substitution": (f"bash scan.sh {_PLAN} > >(sort)", _WARNED),
    "process-substitution-clean": ("bash scan.sh clean > >(sort)", _SILENT),
}


@pytest.mark.parametrize(("command", "expected"), CASES.values(), ids=CASES)
def test_the_spelling_of_a_run(
    project: Path, handler: QuarantineArtefactReadGuardHandler, command: str, expected: str
) -> None:
    assert _verdict(handler, command, project) == expected
