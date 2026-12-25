"""Which lint findings an edit brought in (GitHub #1095)."""

from __future__ import annotations

from typing import Any

import pytest

from claude_code_hooks_daemon.strategies.lint.edit_comparison import (
    introduced_findings,
    text_before_edit,
)
from claude_code_hooks_daemon.strategies.lint.protocol import LintFinding, ListsFindingsOfText
from claude_code_hooks_daemon.strategies.lint.python_strategy import PythonLintStrategy
from claude_code_hooks_daemon.strategies.lint.shell_strategy import ShellLintStrategy


def _edit(old: str, new: str, **more: Any) -> dict[str, Any]:
    response = more.pop("response", None)
    event: dict[str, Any] = {
        "tool_name": "Edit",
        "tool_input": {"old_string": old, "new_string": new, **more},
    }
    if response is not None:
        event["tool_response"] = response
    return event


class TestTheTextBeforeAnEdit:
    def test_the_replacement_is_taken_back(self) -> None:
        assert text_before_edit(_edit("old", "new"), "a\nnew\nb\n") == "a\nold\nb\n"

    def test_a_new_text_standing_twice_gives_no_answer(self) -> None:
        assert text_before_edit(_edit("old", "new"), "new\nnew\n") is None

    def test_a_new_text_overlapping_itself_gives_no_answer(self) -> None:
        assert text_before_edit(_edit("b", "aa"), "aaa") is None

    def test_a_new_text_that_is_gone_gives_no_answer(self) -> None:
        assert text_before_edit(_edit("old", "new"), "reformatted\n") is None

    def test_a_deletion_cannot_be_placed(self) -> None:
        assert text_before_edit(_edit("old", ""), "a\n") is None

    def test_a_text_the_tool_reports_is_used_for_a_deletion(self) -> None:
        event = _edit("old\n", "", response={"originalFile": "old\na\n"})
        assert text_before_edit(event, "a\n") == "old\na\n"

    def test_a_text_the_tool_reports_is_used_when_every_place_changed(self) -> None:
        event = _edit("x", "y", replace_all=True, response={"originalFile": "x y x"})
        assert text_before_edit(event, "y y y") == "x y x"

    def test_a_reported_text_the_edit_does_not_lead_from_is_not_used(self) -> None:
        event = _edit("x", "y", replace_all=True, response={"originalFile": "other"})
        assert text_before_edit(event, "y y") is None

    @pytest.mark.parametrize("response", ["text", {"originalFile": None}, {}])
    def test_a_response_without_a_text_falls_back(self, response: Any) -> None:
        assert text_before_edit(_edit("old", "new", response=response), "new") == "old"

    @pytest.mark.parametrize("tool", ["Write", "Bash"])
    def test_only_an_edit_has_one(self, tool: str) -> None:
        assert text_before_edit({**_edit("old", "new"), "tool_name": tool}, "new") is None

    def test_an_edit_without_its_strings_has_none(self) -> None:
        assert text_before_edit({"tool_name": "Edit", "tool_input": {}}, "new") is None


class TestTheFindingsAnEditBroughtIn:
    def test_a_finding_that_only_moved_is_not_new(self) -> None:
        before, after = "a\nbad\n", "a\nb\nbad\n"
        assert (
            introduced_findings(
                before, [LintFinding("R1", "m", 2)], after, [LintFinding("R1", "m", 3)]
            )
            == []
        )

    def test_a_second_one_on_an_equal_line_is_new(self) -> None:
        found = [LintFinding("R1", "m", 1), LintFinding("R1", "m", 2)]
        assert introduced_findings("bad\n", found[:1], "bad\nbad\n", found) == found[1:]

    def test_another_rule_on_the_same_line_is_new(self) -> None:
        new = LintFinding("R2", "m", 1)
        assert introduced_findings("bad\n", [LintFinding("R1", "m", 1)], "bad\n", [new]) == [new]

    def test_a_changed_line_is_judged_again(self) -> None:
        found = LintFinding("R1", "m", 1)
        assert introduced_findings("bad\n", [found], "worse\n", [found]) == [found]

    def test_a_line_number_in_the_message_does_not_count(self) -> None:
        before = LintFinding("F811", "redefinition of `x` from line 1", 3)
        after = LintFinding("F811", "redefinition of `x` from line 2", 4)
        assert introduced_findings("x\ny\nz\n", [before], "n\nx\ny\nz\n", [after]) == []

    def test_a_finding_past_the_end_is_compared_too(self) -> None:
        found = LintFinding("W292", "m", 9)
        assert introduced_findings("a", [found], "a", [found]) == []


class TestTheStrategiesThatListFindings:
    @pytest.mark.parametrize(
        ("strategy", "command", "expected"),
        [
            (ShellLintStrategy(), "shellcheck -x {file}", "shellcheck -x -f json -"),
            (
                ShellLintStrategy(),
                "shellcheck -x -S warning {file}",
                "shellcheck -x -S warning -f json -",
            ),
            (ShellLintStrategy(), "shellcheck -f gcc {file}", None),
            (ShellLintStrategy(), "shellcheck --format=gcc {file}", None),
            (ShellLintStrategy(), "my-linter {file}", None),
            (ShellLintStrategy(), "shellcheck {file} -x", None),
            (
                PythonLintStrategy(),
                "ruff check {file}",
                "ruff check --output-format json --stdin-filename {file} -",
            ),
            (
                PythonLintStrategy(),
                "ruff check --select F {file}",
                "ruff check --select F --output-format json --stdin-filename {file} -",
            ),
            (PythonLintStrategy(), "ruff check --output-format=github {file}", None),
            (PythonLintStrategy(), "ruff check --fix {file}", None),
            (PythonLintStrategy(), "mypy {file}", None),
        ],
    )
    def test_the_command_for_a_text(
        self, strategy: ListsFindingsOfText, command: str, expected: str | None
    ) -> None:
        assert isinstance(strategy, ListsFindingsOfText)
        assert strategy.text_lint_command(command) == expected

    @pytest.mark.parametrize(
        ("strategy", "command", "expected"),
        [
            (ShellLintStrategy(), "shellcheck -x {file}", "shellcheck -x -f json {file}"),
            (PythonLintStrategy(), "ruff check {file}", "ruff check --output-format json {file}"),
            (ShellLintStrategy(), "shellcheck -f gcc {file}", None),
            (PythonLintStrategy(), "ruff check --fix {file}", None),
        ],
    )
    def test_the_command_for_the_file_itself(
        self, strategy: ListsFindingsOfText, command: str, expected: str | None
    ) -> None:
        assert strategy.text_lint_command(command, of_file=True) == expected

    def test_shellcheck_findings_are_read(self) -> None:
        output = '[{"line": 5, "code": 2086, "message": "Double quote"}]'
        assert ShellLintStrategy().read_findings(output) == [
            LintFinding("SC2086", "Double quote", 5)
        ]

    def test_ruff_findings_are_read(self) -> None:
        output = '[{"code": null, "message": "bad syntax", "location": {"row": 2, "column": 1}}]'
        assert PythonLintStrategy().read_findings(output) == [LintFinding("", "bad syntax", 2)]

    @pytest.mark.parametrize("strategy", [ShellLintStrategy(), PythonLintStrategy()])
    @pytest.mark.parametrize("output", ["", "no json", "{}", "[1]", '[{"line": 1}]'])
    def test_an_output_of_another_shape_is_no_answer(
        self, strategy: ListsFindingsOfText, output: str
    ) -> None:
        assert strategy.read_findings(output) is None
