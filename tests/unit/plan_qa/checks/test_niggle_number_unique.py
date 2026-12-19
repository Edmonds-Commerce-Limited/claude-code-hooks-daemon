"""Tests for the niggle-number-unique tree check (Plan 00649, T10a).

Two clones that append a niggle at the same time pick the same number, and the
union merge on the plans branch keeps both rows. Numbering restarted across the
early ledgers, so the rule is per ledger: one row per niggle number across that
ledger's index files (PLAN.md and STATUS-INDEX.md).
"""

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import PlanWorkflowQaConfig
from claude_code_hooks_daemon.plan_qa.checks.niggle_number_unique import CHECKS
from claude_code_hooks_daemon.plan_qa.context import staged_context
from claude_code_hooks_daemon.plan_qa.gitfacts import GitFacts
from claude_code_hooks_daemon.plan_qa.model import PlanTree
from claude_code_hooks_daemon.plan_qa.types import CheckContext, Level, Stage
from tests.support.git_fixtures import git_setup_timeout

_PLAN_DIR_REL = "CLAUDE/Plan"
_EN_DASH = chr(0x2013)
_HEADER = "| #    | Verdict | Status  |\n| ---- | ------- | ------- |\n"


def _ledger(root: Path, name: str, rows: str, index_name: str = "STATUS-INDEX.md") -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "PLAN.md").write_text(
        f"# Plan {name.split('-')[0]}: niggles ledger\n\n**Status**: In Progress\n"
    )
    (folder / index_name).write_text(f"# Index\n\n{_HEADER}{rows}")
    return folder


def _row(number: int, verdict: str) -> str:
    return f"| N{number} | {verdict} | ⬜ Open |\n"


def _context(project: Path) -> CheckContext:
    return CheckContext(
        project_root=project,
        plan_dir_rel=_PLAN_DIR_REL,
        tree=PlanTree.scan(project / _PLAN_DIR_REL),
    )


@pytest.fixture
def plan_root(tmp_path: Path) -> Path:
    root = tmp_path / _PLAN_DIR_REL
    (root / "Completed").mkdir(parents=True)
    return root


class TestSpec:
    def test_commit_and_sweep_share_one_rule(self) -> None:
        commit_spec, sweep_spec = CHECKS
        assert commit_spec.check_id == sweep_spec.check_id == "niggle-number-unique"
        assert {commit_spec.stage, sweep_spec.stage} == {Stage.COMMIT, Stage.SWEEP}
        assert commit_spec.level == sweep_spec.level == Level.BLOCK
        assert commit_spec.run is sweep_spec.run

    def test_the_check_is_registered(self) -> None:
        from claude_code_hooks_daemon.plan_qa.checks import all_checks

        assert "niggle-number-unique" in {spec.check_id for spec in all_checks()}


class TestFindings:
    def test_no_tree_reports_nothing(self, tmp_path: Path) -> None:
        context = CheckContext(project_root=tmp_path, plan_dir_rel=_PLAN_DIR_REL)
        assert CHECKS[0].run(context) == []

    def test_distinct_numbers_pass(self, plan_root: Path, tmp_path: Path) -> None:
        _ledger(plan_root, "00474-niggles-ledger-seventeen", _row(2, "b") + _row(1, "a"))
        assert CHECKS[0].run(_context(tmp_path)) == []

    def test_a_number_on_two_rows_blocks(self, plan_root: Path, tmp_path: Path) -> None:
        _ledger(
            plan_root,
            "00474-niggles-ledger-seventeen",
            _row(949, "from clone one") + _row(949, "from clone two") + _row(948, "c"),
        )
        findings = CHECKS[0].run(_context(tmp_path))
        assert len(findings) == 1
        assert findings[0].level == Level.BLOCK
        assert "N949" in findings[0].message
        assert "00474-niggles-ledger-seventeen" in findings[0].message

    def test_the_rule_spans_a_ledgers_plan_and_status_index(
        self, plan_root: Path, tmp_path: Path
    ) -> None:
        folder = _ledger(plan_root, "00474-niggles-ledger-seventeen", _row(7, "a"))
        (folder / "PLAN.md").write_text(
            "# Plan 00474: niggles ledger\n\n**Status**: In Progress\n\n" + _HEADER + _row(7, "b")
        )
        assert len(CHECKS[0].run(_context(tmp_path))) == 1

    def test_numbers_restart_across_ledgers_without_a_finding(
        self, plan_root: Path, tmp_path: Path
    ) -> None:
        _ledger(plan_root, "00474-niggles-ledger-seventeen", _row(1, "a"))
        _ledger(plan_root / "Completed", "00413-niggles-ledger-thirteen", _row(1, "b"), "PLAN.md")
        assert CHECKS[0].run(_context(tmp_path)) == []

    def test_an_archived_ledger_is_checked_too(self, plan_root: Path, tmp_path: Path) -> None:
        _ledger(
            plan_root / "Completed",
            "00413-niggles-ledger-thirteen",
            _row(3, "a") + _row(3, "b"),
            "PLAN.md",
        )
        assert len(CHECKS[0].run(_context(tmp_path))) == 1

    def test_a_plan_that_is_not_a_ledger_is_ignored(self, plan_root: Path, tmp_path: Path) -> None:
        _ledger(plan_root, "00500-some-feature", _row(3, "a") + _row(3, "b"))
        assert CHECKS[0].run(_context(tmp_path)) == []

    def test_two_write_ups_headed_with_one_number_block(
        self, plan_root: Path, tmp_path: Path
    ) -> None:
        """N954: the index can be clean while two write-ups share a number."""
        folder = _ledger(plan_root, "00474-niggles-ledger-seventeen", _row(621, "a"))
        (folder / "NIGGLES.md").write_text(
            "# Niggles\n\n### N621 — a park fails on config.lock\n\nx\n\n"
            "### N621 — WorktreeRemove on a fixed budget\n\ny\n"
        )
        findings = CHECKS[0].run(_context(tmp_path))
        assert len(findings) == 1
        assert "N621" in findings[0].message

    @pytest.mark.parametrize(
        "second",
        [
            "### N621 - typed with a hyphen",
            f"### N621 {_EN_DASH} an en dash",
            "### N621: a colon",
            "### N621—no space",
            "#### N621 — one level deeper",
        ],
    )
    def test_other_separators_count_as_the_same_heading(
        self, plan_root: Path, tmp_path: Path, second: str
    ) -> None:
        """Review r4 2: an agent typing another separator must not hide a duplicate."""
        folder = _ledger(plan_root, "00474-niggles-ledger-seventeen", _row(621, "a"))
        (folder / "NIGGLES.md").write_text(f"### N621 — the first\n\nx\n\n{second}\n\ny\n")
        assert len(CHECKS[0].run(_context(tmp_path))) == 1

    @pytest.mark.parametrize(
        "range_heading",
        [f"### N12{_EN_DASH}N15 — a batch", "### N12-N15 — a batch", "### N12 to N15 — batch"],
    )
    def test_a_range_heading_is_not_a_heading_for_its_first_number(
        self, plan_root: Path, tmp_path: Path, range_heading: str
    ) -> None:
        folder = _ledger(plan_root, "00474-niggles-ledger-seventeen", _row(12, "a"))
        (folder / "NIGGLES.md").write_text(f"### N12 — its own\n\nx\n\n{range_heading}\n\ny\n")
        assert CHECKS[0].run(_context(tmp_path)) == []

    def test_a_reopen_heading_keeps_its_number_without_a_finding(
        self, plan_root: Path, tmp_path: Path
    ) -> None:
        folder = _ledger(plan_root, "00474-niggles-ledger-seventeen", _row(744, "a"))
        (folder / "NIGGLES.md").write_text(
            "### N744 — the guard refused a Write\n\nx\n\n"
            "### N744 reopened — the message-body half\n\ny\n"
        )
        assert CHECKS[0].run(_context(tmp_path)) == []

    def test_one_heading_and_one_row_for_a_number_is_not_a_duplicate(
        self, plan_root: Path, tmp_path: Path
    ) -> None:
        folder = _ledger(plan_root, "00474-niggles-ledger-seventeen", _row(5, "a"))
        (folder / "NIGGLES.md").write_text("### N5 — a niggle\n\nx\n")
        assert CHECKS[0].run(_context(tmp_path)) == []

    def test_a_number_mentioned_outside_the_first_cell_is_not_a_row(
        self, plan_root: Path, tmp_path: Path
    ) -> None:
        _ledger(
            plan_root,
            "00474-niggles-ledger-seventeen",
            _row(5, "a") + "| N6 | duplicates N5 | ⬜ Open |\n",
        )
        assert CHECKS[0].run(_context(tmp_path)) == []


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
    )


class TestCommitScope:
    """A duplicate the commit inherited advises; one it creates blocks (Plan 00343)."""

    @pytest.fixture
    def repo(self, tmp_path: Path) -> Path:
        root = tmp_path / "repo"
        (root / "src").mkdir(parents=True)
        _ledger(root / _PLAN_DIR_REL, "00474-niggles-ledger-seventeen", _row(9, "a"))
        _git(root, "init")
        _git(root, "config", "user.email", "test@example.com")
        _git(root, "config", "user.name", "Test User")
        _git(root, "add", "-A")
        _git(root, "commit", "-m", "initial")
        return root

    def _levels(self, root: Path) -> list[Level]:
        context = CheckContext(
            project_root=root,
            plan_dir_rel=_PLAN_DIR_REL,
            tree=PlanTree.scan(root / _PLAN_DIR_REL),
            gitfacts=GitFacts(root),
        )
        return [finding.level for finding in CHECKS[0].run(context)]

    def test_a_duplicate_this_commit_adds_blocks(self, repo: Path) -> None:
        index = repo / _PLAN_DIR_REL / "00474-niggles-ledger-seventeen" / "STATUS-INDEX.md"
        index.write_text(index.read_text() + _row(9, "b"))
        _git(repo, "add", "-A")
        assert self._levels(repo) == [Level.BLOCK]

    def test_the_commit_gates_view_reads_the_ledger_index_and_write_ups(self, repo: Path) -> None:
        """PR #671 CI: the gate's index view had no text for STATUS-INDEX.md (KeyError)."""
        ledger = repo / _PLAN_DIR_REL / "00474-niggles-ledger-seventeen"
        (ledger / "STATUS-INDEX.md").write_text(
            (ledger / "STATUS-INDEX.md").read_text() + _row(9, "b")
        )
        (ledger / "NIGGLES.md").write_text("### N3 — one\n\n### N3 — two\n")
        _git(repo, "add", "-A")
        context = staged_context(repo, _PLAN_DIR_REL, PlanWorkflowQaConfig())

        findings = CHECKS[0].run(context)

        assert [finding.message for finding in findings] == [
            "Niggles ledger 00474-niggles-ledger-seventeen numbers more than one entry N3, N9"
        ]

    def test_a_duplicate_already_committed_only_advises(self, repo: Path) -> None:
        index = repo / _PLAN_DIR_REL / "00474-niggles-ledger-seventeen" / "STATUS-INDEX.md"
        index.write_text(index.read_text() + _row(9, "b"))
        _git(repo, "add", "-A")
        _git(repo, "commit", "-m", "inherit the duplicate")
        (repo / "src" / "thing.py").write_text("x = 1\n")
        _git(repo, "add", "-A")
        assert self._levels(repo) == [Level.ADVISE]
