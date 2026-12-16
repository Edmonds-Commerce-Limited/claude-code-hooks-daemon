"""The creation report: one builder for the preflight command and the creation deny (Plan 00594 4.1)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any, Final

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.branch_guard import VALID_ROUTES
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core.branch_creation import (
    LABELS_RELATIVE_PATH,
    creation_report,
    creation_verdict,
    read_labels,
    render_creation_report,
    write_labels,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)
from tests.support.git_fixtures import age_branch_reflog

NOW: Final[int] = 1_800_000_000
DAY: Final[int] = 86_400


def _git(repo: Path, *args: str, days_ago: float = 0) -> str:
    stamp = f"@{int(NOW - days_ago * DAY)} +0000"
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_AUTHOR_DATE": stamp,
        "GIT_COMMITTER_DATE": stamp,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root", days_ago=40)
    return root


def _open(repo: Path, name: str) -> None:
    """An open work branch: one commit that changes a file."""
    _git(repo, "checkout", "-q", "-b", name, "main")
    (repo / f"{name}.txt").write_text(name)
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", name, days_ago=1)
    _git(repo, "checkout", "-q", "main")


def _park(repo: Path, name: str, *, days_ago: float = 1) -> None:
    _git(repo, "checkout", "-q", name)
    _git(
        repo,
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "Park branch",
        "-m",
        "Parked-Reason: waiting\nParked-By: t",
        days_ago=days_ago,
    )
    _git(repo, "checkout", "-q", "main")


def _merged(repo: Path, name: str) -> None:
    _git(repo, "branch", name, "main")
    # A branch just created at the default tip is open work (N826); this one is old.
    age_branch_reflog(repo, name, hours=48)


def _merged_pair(repo: Path) -> None:
    """Two merged branches at distinct tips: one more than a merged cap of 1."""
    _merged(repo, "done")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "main moves on")
    _merged(repo, "done2")


def _config(**extra: Any) -> BranchesConfig:
    return BranchesConfig.model_validate(
        {
            "default": "main",
            "wip": {"cap": 50, "mode": "block", "count_remote": True},
            "duplicates": {"mode": "off"},
            **extra,
        }
    )


def _blocked_repo(
    repo: Path, state: str
) -> tuple[BranchesConfig, dict[str, dict[str, str | None]]]:
    """A repository in one blocked state; returns its config and labels snapshot."""
    labels: dict[str, dict[str, str | None]] = {}
    if state == RuleID.BRANCH_WIP_CAP:
        _open(repo, "one")
        _open(repo, "two")
        return (
            _config(wip={"cap": 2, "mode": "block", "count_remote": True, "creation_grace": 0}),
            labels,
        )
    if state == RuleID.BRANCH_DORMANT:
        _open(repo, "stale")
        labels["stale"] = {"group": "dormant", "action": None, "stage": "block"}
        return _config(), labels
    if state == RuleID.BRANCH_PARKED_POOL:
        for name in ("held", "held2"):
            _open(repo, name)
            _park(repo, name)
        return _config(parked={"cap": 1}), labels
    _merged_pair(repo)
    return _config(merged={"cap": 1}), labels


BLOCKED_STATES: Final[list[str]] = [
    RuleID.BRANCH_WIP_CAP,
    RuleID.BRANCH_DORMANT,
    RuleID.BRANCH_PARKED_POOL,
    RuleID.BRANCH_MERGED_POOL,
]
#: Plan 00656 R3: under the open cap only these refuse; dormancy and merged are advice.
REFUSING_STATES: Final[list[str]] = [RuleID.BRANCH_WIP_CAP, RuleID.BRANCH_PARKED_POOL]
ADVISORY_UNDER_CAP: Final[list[str]] = [RuleID.BRANCH_DORMANT, RuleID.BRANCH_MERGED_POOL]


class TestReportAndVerdictAgree:
    @pytest.mark.parametrize("state", ADVISORY_UNDER_CAP)
    def test_under_the_open_cap_dormant_and_merged_only_warn(self, repo: Path, state: str) -> None:
        config, labels = _blocked_repo(repo, state)
        report = creation_report(repo, config, "fresh", labels=labels, now=NOW)
        verdict = creation_verdict(repo, config, "fresh", labels=labels, now=NOW)
        assert verdict.decision == "warn"
        assert [b.rule_id for b in report.blockers] == [state]
        assert report.blockers[0].refuses is False

    @pytest.mark.parametrize("state", REFUSING_STATES)
    def test_report_blocker_matches_the_verdict(self, repo: Path, state: str) -> None:
        config, labels = _blocked_repo(repo, state)
        report = creation_report(repo, config, "fresh", labels=labels, now=NOW)
        verdict = creation_verdict(repo, config, "fresh", labels=labels, now=NOW)
        assert verdict.decision == "deny"
        assert verdict.rule_id == state
        assert [b.rule_id for b in report.blockers] == [state]
        assert report.blockers[0].refuses is True
        assert verdict.lines == tuple(render_creation_report(report))

    @pytest.mark.parametrize("state", BLOCKED_STATES)
    def test_every_blocker_names_a_fix_command(self, repo: Path, state: str) -> None:
        config, labels = _blocked_repo(repo, state)
        report = creation_report(repo, config, "fresh", labels=labels, now=NOW)
        assert report.blockers[0].fixes, "a blocker without its exact command"
        text = "\n".join(render_creation_report(report))
        for fix in report.blockers[0].fixes:
            assert fix in text

    @pytest.mark.parametrize("state", BLOCKED_STATES)
    def test_every_blocker_lists_the_valid_routes(self, repo: Path, state: str) -> None:
        config, labels = _blocked_repo(repo, state)
        report = creation_report(repo, config, "fresh", labels=labels, now=NOW)
        assert VALID_ROUTES in "\n".join(render_creation_report(report))

    def test_a_clean_repository_has_no_blockers(self, repo: Path) -> None:
        report = creation_report(repo, _config(), "fresh", now=NOW)
        assert report.blockers == ()
        assert report.may_create is True

    def test_every_pool_is_listed_not_only_the_first_that_trips(self, repo: Path) -> None:
        _open(repo, "one")
        _open(repo, "two")
        _open(repo, "held")
        _park(repo, "held")
        _open(repo, "held2")
        _park(repo, "held2")
        _merged_pair(repo)
        config = _config(
            wip={"cap": 2, "mode": "block", "count_remote": True},
            parked={"cap": 1},
            merged={"cap": 1},
        )
        report = creation_report(repo, config, "fresh", now=NOW)
        assert [b.rule_id for b in report.blockers] == [
            RuleID.BRANCH_WIP_CAP,
            RuleID.BRANCH_PARKED_POOL,
            RuleID.BRANCH_MERGED_POOL,
        ]
        # The open pool is only at its cap (grace), so it warns; the parked pool is over and
        # refuses; the merged pool is over but, under the open cap, only warns (Plan 00656 R3).
        assert [b.refuses for b in report.blockers] == [False, True, False]
        assert report.may_create is False

    def test_a_warn_mode_pool_is_listed_but_does_not_refuse(self, repo: Path) -> None:
        _merged(repo, "done")
        config = _config(merged={"cap": 1, "mode": "warn"})
        report = creation_report(repo, config, "fresh", now=NOW)
        assert [b.rule_id for b in report.blockers] == [RuleID.BRANCH_MERGED_POOL]
        assert report.blockers[0].refuses is False
        assert report.may_create is True

    def test_a_parked_pool_exactly_at_cap_is_listed_but_does_not_refuse(self, repo: Path) -> None:
        """Issue 387: preflight and the guard share one judgement; at the cap is a warning."""
        _open(repo, "held")
        _park(repo, "held")
        config = _config(parked={"cap": 1})
        report = creation_report(repo, config, "fresh", now=NOW)
        assert [b.rule_id for b in report.blockers] == [RuleID.BRANCH_PARKED_POOL]
        assert report.blockers[0].refuses is False
        assert report.may_create is True
        assert creation_verdict(repo, config, "fresh", now=NOW).decision == "warn"

    def test_an_existing_branch_name_is_a_reset_not_a_creation(self, repo: Path) -> None:
        config, labels = _blocked_repo(repo, RuleID.BRANCH_WIP_CAP)
        report = creation_report(repo, config, "one", labels=labels, now=NOW)
        assert report.blockers == ()


class TestGuardDenyRendersTheReport:
    @pytest.mark.parametrize("state", REFUSING_STATES)
    def test_deny_reason_contains_the_preflight_report(self, repo: Path, state: str) -> None:
        config, labels = _blocked_repo(repo, state)
        write_labels(
            repo / LABELS_RELATIVE_PATH,
            [
                {"name": name, "group": label["group"], "dormancy_stage": label["stage"]}
                for name, label in labels.items()
            ],
        )
        handler = BranchCreationGuardHandler()
        handler._branches = config
        handler._project_root_override = repo
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": "git switch -c fresh"},
            "cwd": str(repo),
        }
        result = handler.handle(hook_input)
        report = creation_report(
            repo, config, "fresh", labels=read_labels(repo / LABELS_RELATIVE_PATH)
        )
        assert result.decision == "deny"
        assert next(b.rule_id for b in report.blockers if b.refuses) == state
        assert "\n".join(render_creation_report(report)) in result.reason
        assert "branch-preflight" in result.reason
