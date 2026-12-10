"""Tests for check ``linear-history-guidance`` (issue #629).

Owner rule: a landing on the default branch is a merge commit, and guidance
recommending fast-forward landings or a linear history must go. The daemon's
own process docs are readable in every client install, so a recipe saying
"fast-forward main" reads, copied out of context, as "main moves only by
fast-forward". This check finds that advice; a reference-clone pull (which
updates a read-only clone and lands nothing) is allow-listed, and a line that
describes the advice in order to forbid it is not advice.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.docs_qa.checks.linear_history_guidance import (
    CHECK_ID,
    CHECKS,
    linear_history_lines,
)
from claude_code_hooks_daemon.docs_qa.context import edit_context, sweep_context
from claude_code_hooks_daemon.docs_qa.corpus import build_and_save_corpus
from claude_code_hooks_daemon.docs_qa.policy import DocumentationPolicy
from claude_code_hooks_daemon.docs_qa.types import CheckContext, CheckStage, Finding, Severity


def _run(stage: CheckStage, context: CheckContext) -> list[Finding]:
    for spec in CHECKS:
        if spec.stage is stage:
            return spec.run(context)
    raise AssertionError(f"no {stage} check registered")


class TestRegistration:
    def test_registers_all_three_stages(self) -> None:
        assert {spec.stage for spec in CHECKS} == {
            CheckStage.EDIT,
            CheckStage.STAGED,
            CheckStage.SWEEP,
        }
        assert all(spec.check_id == CHECK_ID for spec in CHECKS)


class TestAdviceIsFound:
    @pytest.mark.parametrize(
        "line",
        [
            "Then fast-forward main to the parent's head.",
            "fast-forward main to that head's SHA",
            "Fast-forwarding the default branch lands the work.",
            "git checkout main && git merge --ff-only parent-branch",
            "Land with `git merge --ff-only <certified sha>` on main.",
            "Keep history linear: rebase before landing.",
            "We maintain a linear history on main.",
            "main moves only by fast-forward",
            "fast-forwards `main` to that head's SHA (never the branch name).",
            "default branch, `git merge --ff-only <sha>` (the SHA, never the name)",
        ],
    )
    def test_advice_line_is_found(self, line: str) -> None:
        assert [number for number, _ in linear_history_lines(f"# Doc\n\n{line}\n")] == [3]


class TestNonAdviceIsNotFound:
    @pytest.mark.parametrize(
        "line",
        [
            "Never fast-forward main; land with git merge --no-ff.",
            "`git merge --ff-only` into the default branch is blocked.",
            "Do not keep history linear: history is kept as it happened.",
            "A linear history is banned by owner rule.",
            "Update the reference clone with git pull --ff-only.",
            "reference_repos/ clones are synced with `git merge --ff-only origin/main`.",
            "The plans meta branch fast-forwards main's copy after an out-of-tree merge.",
            "git merge --ff-only topic  # on a feature branch",
            "Merge with --no-ff so a merge commit records the landing.",
        ],
    )
    def test_non_advice_line_is_not_found(self, line: str) -> None:
        assert linear_history_lines(f"{line}\n") == []

    def test_reference_clone_paragraph_allows_its_lines(self) -> None:
        content = "## Reference clones\n\nThese are read-only.\nfast-forward main with git pull.\n"
        assert linear_history_lines(content) == []


class TestStages:
    def test_edit_of_a_shipped_doc_blocks(self, tmp_path: Path) -> None:
        path = tmp_path / "CLAUDE" / "QA.md"
        path.parent.mkdir(parents=True)
        path.write_text("", encoding="utf-8")
        context = edit_context(
            project_root=tmp_path,
            policy=DocumentationPolicy(),
            file_path=path,
            file_content="# QA\n\nfast-forward main to the certified sha\n",
            file_exists_before=True,
            file_content_before="# QA\n",
        )
        findings = _run(CheckStage.EDIT, context)
        assert len(findings) == 1
        assert findings[0].severity is Severity.BLOCK
        assert "CLAUDE/QA.md:3" in findings[0].message

    @pytest.mark.parametrize(
        "rel_path",
        [
            "CLAUDE/Plan/00001-x/PLAN.md",
            "RELEASES/v1.0.0.md",
            "CHANGELOG.md",
            "CLAUDE/UPGRADES/x.md",
        ],
    )
    def test_historical_records_are_not_judged(self, tmp_path: Path, rel_path: str) -> None:
        path = tmp_path / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
        context = edit_context(
            project_root=tmp_path,
            policy=DocumentationPolicy(),
            file_path=path,
            file_content="fast-forward main to the parent\n",
            file_exists_before=True,
            file_content_before="",
        )
        assert _run(CheckStage.EDIT, context) == []

    def test_the_sweep_reports_every_instance_as_advisory(self, tmp_path: Path) -> None:
        doc = tmp_path / "CLAUDE" / "Worktree.md"
        doc.parent.mkdir(parents=True)
        doc.write_text("# W\n\nfast-forward main to that head\n\nkeep history linear\n", "utf-8")
        policy = DocumentationPolicy()
        corpus = build_and_save_corpus(tmp_path, policy, tmp_path / "untracked" / "index.json")
        context = sweep_context(project_root=tmp_path, policy=policy, corpus=corpus)
        findings = _run(CheckStage.SWEEP, context)
        assert len(findings) == 2
        assert {finding.severity for finding in findings} == {Severity.ADVISE}
