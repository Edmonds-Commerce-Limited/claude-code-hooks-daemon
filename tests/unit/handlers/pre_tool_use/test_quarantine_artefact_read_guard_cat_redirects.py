"""Plan 00672: a ``cat`` with a file operand is judged as a read whatever its redirects.

``cat > file <<EOF`` authors a file: only stdin or a heredoc feeds it. A ``cat`` that names a
file operand reads it, and the redirects after it (``2>/dev/null``, ``2>&1``, ``> out``) only
say where the output goes. Fixtures reuse ``test_quarantine_artefact_read_guard``; the
artefact lives in ``tmp_path``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.handlers.pre_tool_use.test_quarantine_artefact_read_guard import (
    _fresh_index_cache,
    _hook_input,
    _host_independent_deadlines,
    _indexed,
    _reset_disclosure_tracker,
    handler,
)

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use.quarantine_artefact_read_guard import (
    QuarantineArtefactReadGuardHandler,
)

_ = (_fresh_index_cache, _host_independent_deadlines, _reset_disclosure_tracker, handler)

_PLAN = "CLAUDE/Plan/00001-topic"
_ARTEFACT = "topic-opus-security-DETAIL.md"
_DENY_RULE = "R-QUARANTINE-ARTEFACT-READ"


@pytest.fixture
def project(
    tmp_path: Path, handler: QuarantineArtefactReadGuardHandler, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A project with a DETAIL artefact in a plan folder."""
    plan = tmp_path / _PLAN
    plan.mkdir(parents=True)
    (plan / _ARTEFACT).write_text("raw")
    _indexed(handler, tmp_path, monkeypatch)
    return tmp_path


def _said(handler: QuarantineArtefactReadGuardHandler, command: str, root: Path) -> tuple[str, str]:
    result = handler.handle(_hook_input("Bash", {"command": command}, cwd=root))
    said = [result.reason or "", result.guidance or "", *(result.context or [])]
    return result.decision, "\n".join(said)


_READS = {
    "dev-null": "cat {a} 2>/dev/null",
    "stderr-to-stdout": "cat {a} 2>&1",
    "bash-c": "bash -c 'cat {a} 2>&1'",
    "to-file": "cat {a} > {o}",
    "append": "cat {a} >> {o}",
    "option-to-file": "cat -n {a} > {o}",
}


class TestACatWithAFileOperandIsARead:
    @pytest.mark.parametrize("shape", _READS.values(), ids=_READS.keys())
    def test_it_is_denied(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path, shape: str
    ) -> None:
        artefact = project / _PLAN / _ARTEFACT
        command = shape.format(a=artefact, o=project / "out.txt")
        decision, said = _said(handler, command, project)
        assert decision == Decision.DENY, said
        assert _DENY_RULE in said, said


_AUTHORING = {
    "heredoc": "cat > {o} <<'EOF'\nplain text\nEOF",
    "dash-stdin": "cat - > {o}",
    "stdin-only": "cat > {o}",
    "echo": "echo hi > {o}",
}


class TestAuthoringStaysAllowed:
    @pytest.mark.parametrize("shape", _AUTHORING.values(), ids=_AUTHORING.keys())
    def test_it_is_allowed(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path, shape: str
    ) -> None:
        decision, said = _said(handler, shape.format(o=project / "out.txt"), project)
        assert decision == Decision.ALLOW, said


class TestAHeredocBodyNamingTheArtefactFile:
    def test_behaviour_is_recorded(
        self, handler: QuarantineArtefactReadGuardHandler, project: Path
    ) -> None:
        """Pins the verdict for a heredoc whose BODY names the artefact (unchanged by the fix)."""
        command = f"cat > {project / 'out.txt'} <<'EOF'\nsee {_ARTEFACT}\nEOF"
        decision, said = _said(handler, command, project)
        assert decision == Decision.ALLOW, said
