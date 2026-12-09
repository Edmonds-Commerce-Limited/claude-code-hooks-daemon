"""QA verbs exit non-zero only for block-level findings (issue #542).

``plan-qa --sweep`` printed "0 block, 4 advise" and exited 1, so a script
could not tell a clean-with-advice tree from a failing one. The exit code now
follows severity: 0 when clean or advise-only, 1 when any block finding exists.
"""

import argparse
from pathlib import Path

import pytest

from claude_code_hooks_daemon.daemon import cli
from claude_code_hooks_daemon.docs_qa import runner as docs_runner
from claude_code_hooks_daemon.docs_qa.types import Finding as DocsFinding
from claude_code_hooks_daemon.docs_qa.types import Severity
from claude_code_hooks_daemon.plan_qa import runner as plan_runner
from claude_code_hooks_daemon.plan_qa.types import Finding as PlanFinding
from claude_code_hooks_daemon.plan_qa.types import Level


def _plan_finding(level: Level) -> PlanFinding:
    return PlanFinding(check_id="x", level=level, message="m", remediation="r")


def _docs_finding(severity: Severity) -> DocsFinding:
    return DocsFinding(check_id="x", severity=severity, message="m", remediation="r")


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "CLAUDE" / "Plan").mkdir(parents=True)
    (root / ".claude").mkdir()
    (root / ".claude" / "hooks-daemon.yaml").write_text("plan_workflow:\n  enabled: true\n")
    (root / "src" / "claude_code_hooks_daemon").mkdir(parents=True)
    return root


def _args(root: Path) -> argparse.Namespace:
    return argparse.Namespace(
        project_root=root,
        sweep=True,
        check_staged=False,
        lint=None,
        json_output=False,
        list_checks=False,
    )


class TestPlanQaExitCode:
    @pytest.mark.parametrize(
        ("levels", "expected"),
        [
            ([], 0),
            ([Level.ADVISE, Level.ADVISE], 0),
            ([Level.ADVISE, Level.BLOCK], 1),
            ([Level.BLOCK], 1),
        ],
    )
    def test_exit_code_follows_severity(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        levels: list[Level],
        expected: int,
    ) -> None:
        findings = [_plan_finding(level) for level in levels]
        monkeypatch.setattr(plan_runner, "run_stage", lambda *a, **k: findings)
        assert cli.cmd_plan_qa(_args(_project(tmp_path))) == expected


class TestDocsQaExitCode:
    @pytest.mark.parametrize(
        ("severities", "expected"),
        [
            ([], 0),
            ([Severity.ADVISE], 0),
            ([Severity.ADVISE, Severity.BLOCK], 1),
            ([Severity.BLOCK], 1),
        ],
    )
    def test_exit_code_follows_severity(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        severities: list[Severity],
        expected: int,
    ) -> None:
        findings = [_docs_finding(severity) for severity in severities]
        monkeypatch.setattr(docs_runner, "run_stage", lambda *a, **k: findings)
        assert cli.cmd_docs_qa(_args(_project(tmp_path))) == expected
