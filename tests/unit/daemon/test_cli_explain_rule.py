"""Tests for `hooks-daemon explain-rule` / `explain-handler` (Plan 00116 Task 6.1).

Exercised against the REAL handlers package (no fixtures/mocking) so this
is also the integration test the plan calls for: `explain-rule
R-GIT-RESET-HARD` must return `destructive_git`'s full verbose text, with
zero bespoke wiring for that handler.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.dbf import DefectClass, DefenceBeforeFix
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.daemon.cli import cmd_explain_handler, cmd_explain_rule

# This test file lives at tests/unit/daemon/, three levels below the repo
# root — used as a real project root (it carries a real .claude/hooks-daemon.yaml)
# so ProjectContext-dependent handlers can be exercised for real rather than
# skipped, without inventing a synthetic fixture project.
_REPO_ROOT = Path(__file__).resolve().parents[3]


def _rule_args(**overrides: Any) -> argparse.Namespace:
    values: dict[str, Any] = {"rule_id": None, "list_rules": False, "project_root": None}
    values.update(overrides)
    return argparse.Namespace(**values)


def _handler_args(**overrides: Any) -> argparse.Namespace:
    values: dict[str, Any] = {"name": None, "list_handlers": False, "project_root": None}
    values.update(overrides)
    return argparse.Namespace(**values)


class TestCmdExplainRule:
    def test_known_id_prints_full_verbose_text(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = cmd_explain_rule(_rule_args(rule_id="R-GIT-RESET-HARD"))
        assert exit_code == 0
        out = capsys.readouterr().out
        assert "R-GIT-RESET-HARD" in out
        assert "destructive_git" in out
        assert "git reset --hard" in out.lower() or "git reset --hard" in out

    def test_detail_does_not_point_back_at_itself(self, capsys: pytest.CaptureFixture[str]) -> None:
        """Plan 00644: block messages end with an explain-rule pointer; this IS that detail."""
        assert cmd_explain_rule(_rule_args(rule_id="R-GIT-RESET-HARD")) == 0
        assert "Full detail:" not in capsys.readouterr().out

    def test_case_insensitive_and_prefix_tolerant(self) -> None:
        assert cmd_explain_rule(_rule_args(rule_id="git-reset-hard")) == 0

    def test_known_id_names_defence_before_fix_once_after_verbose_text(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_explain_rule(_rule_args(rule_id="R-GIT-RESET-HARD")) == 0
        lines = capsys.readouterr().out.rstrip("\n").splitlines()
        assert lines.count(DefenceBeforeFix.EXPLAIN_LINE) == 1
        assert lines[-1] == DefenceBeforeFix.EXPLAIN_LINE
        assert "https://defence-before-fix.github.io" in DefenceBeforeFix.EXPLAIN_LINE

    def test_defence_rule_names_its_defect_class_not_the_guardrail_line(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_explain_rule(_rule_args(rule_id="R-QA-SUPPRESSION")) == 0
        lines = capsys.readouterr().out.splitlines()
        assert DefenceBeforeFix.defence_line(DefectClass.QA_SUPPRESSION) in lines
        assert DefenceBeforeFix.GUARDRAIL_LINE not in lines
        assert lines[-1] == DefenceBeforeFix.EXPLAIN_LINE

    def test_action_guard_rule_is_called_a_guardrail_not_a_defence(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Owner ruling C1: an action guard is outside the Defence set."""
        assert cmd_explain_rule(_rule_args(rule_id="R-GIT-RESET-HARD")) == 0
        lines = capsys.readouterr().out.splitlines()
        assert DefenceBeforeFix.GUARDRAIL_LINE in lines
        assert not any(line.startswith("Defence for the defect class") for line in lines)
        assert lines[-1] == DefenceBeforeFix.EXPLAIN_LINE

    def test_list_ends_with_a_footer_naming_the_lookup_verb(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_explain_rule(_rule_args(list_rules=True)) == 0
        last = capsys.readouterr().out.rstrip("\n").splitlines()[-1]
        assert "explain-rule <ID>" in last
        assert "\t" not in last

    def test_unknown_id_does_not_print_defence_before_fix_line(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_explain_rule(_rule_args(rule_id="R-TOTALLY-MADE-UP-ZZZZ")) == 1
        captured = capsys.readouterr()
        assert DefenceBeforeFix.EXPLAIN_LINE not in captured.out + captured.err

    def test_unknown_id_lists_near_matches_and_exits_1(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = cmd_explain_rule(_rule_args(rule_id="R-GIT-RESET-HRAD"))
        assert exit_code == 1
        err = capsys.readouterr().err
        assert "R-GIT-RESET-HARD" in err
        assert "--list" in err

    def test_near_matches_of_a_rule_and_a_check_are_ranked_by_similarity(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A check typo ranks the check first, not after the rules that merely share letters."""
        assert cmd_explain_rule(_rule_args(rule_id="plan-doc-siez")) == 1
        err_lines = capsys.readouterr().err.splitlines()
        suggestions = next(line for line in err_lines if line.startswith("Did you mean"))
        first = suggestions.removeprefix("Did you mean: ").split(", ")[0]
        assert first == "plan-doc-size"

    def test_the_classification_line_is_set_off_by_a_blank_line(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_explain_rule(_rule_args(rule_id="R-QA-SUPPRESSION")) == 0
        lines = capsys.readouterr().out.splitlines()
        classification = lines.index(DefenceBeforeFix.defence_line(DefectClass.QA_SUPPRESSION))
        assert lines[classification - 1] == ""

    def test_completely_unknown_id_still_hints_list(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = cmd_explain_rule(_rule_args(rule_id="R-TOTALLY-MADE-UP-ZZZZ"))
        assert exit_code == 1
        err = capsys.readouterr().err
        assert "--list" in err

    def test_list_prints_every_rule_id(self, capsys: pytest.CaptureFixture[str]) -> None:
        exit_code = cmd_explain_rule(_rule_args(list_rules=True))
        assert exit_code == 0
        out = capsys.readouterr().out
        assert "R-GIT-RESET-HARD" in out
        assert "destructive_git" in out

    def test_missing_rule_id_and_no_list_is_a_usage_error(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = cmd_explain_rule(_rule_args())
        assert exit_code == 1
        assert capsys.readouterr().err != ""


class TestCmdExplainHandler:
    def test_known_handler_prints_rule_ids_terse_and_claude_md(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = cmd_explain_handler(_handler_args(name="destructive_git"))
        assert exit_code == 0
        out = capsys.readouterr().out
        assert "R-GIT-RESET-HARD" in out
        assert "destructive_git" in out

    def test_known_handler_names_defence_before_fix_once(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_explain_handler(_handler_args(name="destructive_git")) == 0
        lines = capsys.readouterr().out.splitlines()
        assert lines.count(DefenceBeforeFix.EXPLAIN_LINE) == 1

    def test_defence_handler_names_its_defect_class(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_explain_handler(_handler_args(name="qa_suppression")) == 0
        lines = capsys.readouterr().out.splitlines()
        classification = lines.index(DefenceBeforeFix.defence_line(DefectClass.QA_SUPPRESSION))
        assert lines[classification - 1] == ""

    def test_action_guard_handler_is_called_a_guardrail(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_explain_handler(_handler_args(name="destructive_git")) == 0
        assert DefenceBeforeFix.GUARDRAIL_LINE in capsys.readouterr().out.splitlines()

    def test_case_insensitive_class_name_match(self) -> None:
        assert cmd_explain_handler(_handler_args(name="DestructiveGitHandler")) == 0

    def test_unknown_handler_lists_near_matches_and_exits_1(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = cmd_explain_handler(_handler_args(name="destructive_gitt"))
        assert exit_code == 1
        err = capsys.readouterr().err
        assert "destructive_git" in err

    def test_unknown_handler_hints_explain_handler_list(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """`explain-rule --list` omits rules-less advisory handlers -- the
        hint must point somewhere that enumerates every handler name."""
        exit_code = cmd_explain_handler(_handler_args(name="totally-made-up-zzzz"))
        assert exit_code == 1
        err = capsys.readouterr().err
        assert "explain-handler --list" in err

    def test_missing_name_and_no_list_is_a_usage_error(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code = cmd_explain_handler(_handler_args())
        assert exit_code == 1
        assert capsys.readouterr().err != ""

    def test_list_prints_every_handler_including_rules_less_ones(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The gap `explain-rule --list` has: a handler with NO declared
        rules never appears there, even though `explain-handler <name>`
        answers it just fine."""
        exit_code = cmd_explain_handler(_handler_args(list_handlers=True))
        assert exit_code == 0
        out = capsys.readouterr().out
        assert "destructive_git" in out
        assert "agent_isolation_advisor" in out

    def test_list_with_a_name_still_lists(self, capsys: pytest.CaptureFixture[str]) -> None:
        """--list takes priority over a name, matching explain-rule's own
        --list-takes-priority contract."""
        exit_code = cmd_explain_handler(_handler_args(name="destructive_git", list_handlers=True))
        assert exit_code == 0
        out = capsys.readouterr().out
        assert "agent_isolation_advisor" in out


class TestProjectContextInitialisation:
    """explain-rule/explain-handler must not require a running daemon, but
    they SHOULD initialise ProjectContext when a real project root is
    available so handlers whose constructors read it are not silently
    skipped (the gap DocsGenerator avoids via get_project_path())."""

    def teardown_method(self) -> None:
        ProjectContext.reset()

    def test_explicit_project_root_initialises_project_context(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        ProjectContext.reset()
        with caplog.at_level(logging.ERROR):
            exit_code = cmd_explain_rule(_rule_args(list_rules=True, project_root=str(_REPO_ROOT)))
        assert exit_code == 0
        assert "ProjectContext not initialized" not in caplog.text
        assert ProjectContext.is_initialized()

    def test_missing_project_root_degrades_gracefully(self) -> None:
        """No project root resolvable (e.g. run outside any project) must
        still answer known lookups rather than crash."""
        ProjectContext.reset()
        exit_code = cmd_explain_rule(
            _rule_args(rule_id="R-GIT-RESET-HARD", project_root="/nonexistent-root-xyz")
        )
        assert exit_code == 0

    def test_initialize_failure_warns_on_stderr_but_still_degrades_gracefully(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A config file that resolves but fails to initialise (e.g. a bad
        project layout) must not be silently swallowed at debug level only —
        the CLI user gets a stderr warning, and the command still degrades
        gracefully rather than crashing."""
        ProjectContext.reset()

        def _raise(config_path: Path | str) -> None:
            raise ValueError("synthetic failure for test")

        monkeypatch.setattr(ProjectContext, "initialize", _raise)
        exit_code = cmd_explain_rule(_rule_args(list_rules=True, project_root=str(_REPO_ROOT)))
        assert exit_code == 0
        err = capsys.readouterr().err
        assert "could not initialise project context" in err.lower()
        assert "synthetic failure for test" in err
        assert not ProjectContext.is_initialized()


class TestPluginHandlersResolveThroughTheCli:
    """GitHub #171: the CLI answers for a handler loaded through ``plugins:``."""

    @pytest.fixture(autouse=True)
    def _plugin_project(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from tests.unit.rule_explain.test_lookup import _plugin_project

        root = _plugin_project(tmp_path)
        monkeypatch.setattr(ProjectContext, "project_root", classmethod(lambda cls: root))

    def test_explain_rule_resolves_plugin_rule(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert cmd_explain_rule(_rule_args(rule_id="R-DEMO-PLUGIN-RULE")) == 0
        assert "demo verbose" in capsys.readouterr().out

    def test_explain_handler_resolves_plugin_handler(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_explain_handler(_handler_args(name="demo")) == 0
        assert "demo plugin docs" in capsys.readouterr().out
