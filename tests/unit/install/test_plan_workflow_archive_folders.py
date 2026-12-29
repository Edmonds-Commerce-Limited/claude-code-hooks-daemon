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
    policy = PlanWorkflowQaConfig.model_validate(settings)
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


@pytest.mark.parametrize("which", ["completed_dir", "cancelled_dir"])
@pytest.mark.parametrize("way", ["absolute", "two dots", "a link"])
def test_a_name_that_leads_out_of_the_plan_folder_makes_nothing(
    tmp_path: Path, way: str, which: str
) -> None:
    root, outside = tmp_path / "project", tmp_path / "outside"
    outside.mkdir()
    name = {"absolute": str(outside / "x"), "two dots": "../../../outside/x", "a link": "away"}[way]
    if way == "a link":
        (root / _PLANS).mkdir(parents=True)
        (root / _PLANS / name).symlink_to(outside)
    plans = _deploy(root, {which: name})

    assert list(outside.iterdir()) == []
    other = "Cancelled" if which == "completed_dir" else "Completed"
    assert (plans / other / ".gitkeep").is_file()


def test_a_name_that_leads_out_is_told_once(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        "plan_workflow:\n  enabled: true\n  qa:\n    completed_dir: ../Done\n", encoding="utf-8"
    )
    result = deploy_plan_workflow_if_enabled(tmp_path / "project", config)
    assert result.success
    assert [message for message in result.messages if "../Done" in message] == [
        "Archive folder not made: '../Done' is no folder inside CLAUDE/Plan/"
    ]


@pytest.mark.parametrize("name", ["''", ".", "x/.."], ids=["empty", "a dot", "back again"])
def test_a_name_of_the_plan_folder_itself_makes_nothing(tmp_path: Path, name: str) -> None:
    plans = _deploy(tmp_path, {"cancelled_dir": name})
    assert _folders(plans) == ["Completed"]
    assert not (plans / ".gitkeep").exists()


@pytest.mark.parametrize("name", ["", ".", "x/.."], ids=["empty", "a dot", "back again"])
def test_a_name_of_the_plan_folder_itself_is_told(tmp_path: Path, name: str) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        f"plan_workflow:\n  enabled: true\n  qa:\n    cancelled_dir: '{name}'\n", encoding="utf-8"
    )
    result = deploy_plan_workflow_if_enabled(tmp_path / "project", config)
    assert result.success
    assert f"Archive folder not made: {name!r} is no folder inside CLAUDE/Plan/" in result.messages
    assert f"Created CLAUDE/Plan/{name}/" not in result.messages


def test_an_empty_name_for_the_first_archive_makes_nothing(tmp_path: Path) -> None:
    plans = _deploy(tmp_path, {"completed_dir": "''"})
    assert _folders(plans) == ["Cancelled"]
    assert not (plans / ".gitkeep").exists()


def test_a_nested_name_inside_is_made(tmp_path: Path) -> None:
    plans = _deploy(tmp_path, {"completed_dir": "Archive/Done"})
    assert (plans / "Archive" / "Done" / ".gitkeep").is_file()


def test_the_lifecycle_page_is_written_whole(tmp_path: Path) -> None:
    page = (_deploy(tmp_path, {}) / "CLAUDE.md").read_text(encoding="utf-8")
    assert "{" not in page
    assert "}" not in page
    assert page.count("```") % 2 == 0
    assert page.endswith("`CLAUDE/Plan/Cancelled/NNNNN-description/`.\n")
