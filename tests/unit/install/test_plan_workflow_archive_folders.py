"""The archive folders a deployed plan workflow has, on disk and in a fresh clone."""

from __future__ import annotations

import subprocess
from datetime import date
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import PlanWorkflowQaConfig
from claude_code_hooks_daemon.install.plan_workflow import deploy_plan_workflow_if_enabled
from claude_code_hooks_daemon.plan_qa.context import sweep_context
from claude_code_hooks_daemon.plan_qa.runner import run_stage
from claude_code_hooks_daemon.plan_qa.types import Stage
from tests.support.git_fixtures import git_setup_timeout

_PLANS = "CLAUDE/Plan"
_CASES = {
    "defaults": ({}, ["Cancelled", "Completed"]),
    "own names": ({"completed_dir": "Done", "cancelled_dir": "Dropped"}, ["Done", "Dropped"]),
    "one archive": ({"cancelled_dir": None}, ["Completed"]),
}


def _git(where: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-C", str(where), *arguments],
        check=True,
        capture_output=True,
        timeout=git_setup_timeout(),
    )


def _deploy(root: Path, settings: dict[str, str | None]) -> Path:
    config = root / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"    {key}: {value or 'null'}\n" for key, value in settings.items()]
    section = "  qa:\n" + "".join(lines) if lines else ""
    config.write_text(f"plan_workflow:\n  enabled: true\n{section}", encoding="utf-8")
    assert deploy_plan_workflow_if_enabled(root, config).success
    return root / _PLANS


def _folders(plans: Path) -> list[str]:
    return sorted(entry.name for entry in plans.iterdir() if entry.is_dir())


@pytest.fixture(params=_CASES)
def case(request: pytest.FixtureRequest) -> tuple[dict[str, str | None], list[str]]:
    return _CASES[request.param]


def test_each_configured_archive_is_there(
    tmp_path: Path, case: tuple[dict[str, str | None], list[str]]
) -> None:
    settings, wanted = case
    assert _folders(_deploy(tmp_path, settings)) == wanted


def test_a_fresh_clone_has_them_and_its_sweep_is_clean(
    tmp_path: Path, case: tuple[dict[str, str | None], list[str]]
) -> None:
    settings, wanted = case
    root = tmp_path / "project"
    _deploy(root, settings)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "deployed")
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", str(root), str(clone))

    assert _folders(clone / _PLANS) == wanted
    policy = PlanWorkflowQaConfig(**settings)
    for place in (root, clone):
        context = sweep_context(place, _PLANS, policy, today=date(2026, 12, 29))
        assert [finding.message for finding in run_stage(Stage.SWEEP, context)] == []


def test_the_lifecycle_page_names_them(
    tmp_path: Path, case: tuple[dict[str, str | None], list[str]]
) -> None:
    settings, wanted = case
    page = (_deploy(tmp_path, settings) / "CLAUDE.md").read_text(encoding="utf-8")
    known = {"Cancelled", "Completed", "Done", "Dropped"}
    assert {name for name in known if f"{name}/" in page} == set(wanted)


def test_an_archive_with_a_plan_in_it_gets_no_file(tmp_path: Path) -> None:
    plan = tmp_path / _PLANS / "Completed" / "00001-x" / "PLAN.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("# Plan 00001: x\n", encoding="utf-8")
    plans = _deploy(tmp_path, {})
    assert [entry.name for entry in (plans / "Completed").iterdir()] == ["00001-x"]


def test_a_second_run_changes_nothing(tmp_path: Path) -> None:
    plans = _deploy(tmp_path, {})
    before = {path: path.read_bytes() for path in plans.rglob("*") if path.is_file()}
    _deploy(tmp_path, {})
    assert {path: path.read_bytes() for path in plans.rglob("*") if path.is_file()} == before
