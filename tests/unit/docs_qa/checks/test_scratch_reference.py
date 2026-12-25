"""Tests for check ``scratch-reference`` (Plan 00657): no tracked file names a concrete scratch entry."""

from pathlib import Path
from typing import cast

import pytest

import claude_code_hooks_daemon
from claude_code_hooks_daemon.docs_qa.checks import all_checks, scratch_reference
from claude_code_hooks_daemon.docs_qa.checks.scratch_reference import (
    CHECK_ID,
    CHECKS,
    concrete_references,
)
from claude_code_hooks_daemon.docs_qa.policy import DocumentationPolicy
from claude_code_hooks_daemon.docs_qa.types import (
    CheckContext,
    CheckSpec,
    CheckStage,
    Finding,
    Severity,
)
from claude_code_hooks_daemon.utils.git_facts import GitFactsBase

_CONCRETE = "See `untracked/scratch/s-20261101T000000Z-abcdefgh/notes.md` for the run."
_PLAN = "CLAUDE/Plan/00001-x/PLAN.md"


def _spec(stage: CheckStage) -> CheckSpec:
    return next(spec for spec in CHECKS if spec.stage is stage)


def _edit(
    tmp_path: Path, content: str, before: str | None = None, name: str = _PLAN
) -> list[Finding]:
    context = CheckContext(
        project_root=tmp_path,
        policy=DocumentationPolicy(),
        file_path=tmp_path / name,
        file_content=content,
        file_content_before=before,
    )
    return _spec(CheckStage.EDIT).run(context)


class _Head:
    def __init__(self, head: dict[str, str]) -> None:
        self._head = head

    def head_file_text(self, path: str) -> str | None:
        return self._head.get(path)


def test_no_document_the_daemon_ships_names_a_concrete_entry() -> None:
    """A client cannot fix a finding in a file the daemon deploys (GitHub #1104)."""
    shipped = sorted(Path(claude_code_hooks_daemon.__file__).parent.rglob("*.md"))
    assert any("skills" in path.parts for path in shipped)
    named = {
        path.name: found
        for path in shipped
        if (found := concrete_references(path.read_text(encoding="utf-8")))
    }
    assert named == {}


def test_registered_for_edit_staged_and_sweep() -> None:
    assert {spec.stage for spec in CHECKS} == {
        CheckStage.EDIT,
        CheckStage.STAGED,
        CheckStage.SWEEP,
    }
    assert sum(spec.check_id == CHECK_ID for spec in all_checks()) == 3


class TestWhatIsConcrete:
    @pytest.mark.parametrize(
        "text",
        [
            "untracked/scratch/s-20261101T000000Z-abcdefgh/notes.md",
            "untracked/scratch/bench-run.txt",
            ".claude/worktrees/agent-a1/untracked/scratch/out/a.txt",
            "see untracked/scratch/old-entry",
        ],
    )
    def test_a_concrete_entry_is_found(self, text: str) -> None:
        assert len(concrete_references(text)) == 1

    @pytest.mark.parametrize(
        "text",
        [
            "Write notes under untracked/scratch/.",
            "untracked/scratch/",
            "untracked/scratch/s-<UTC time>-<session id>/",
            "untracked/scratch/<name>/file",
            "untracked/scratch/{entry}",
            "untracked/scratch/s-YYYYMMDDTHHMMSSZ-<id>/",
            "untracked/scratch/NAME/x.md",
            "untracked/scratch-archive/a1.tar",
            "the untracked/scratch tree is swept",
        ],
    )
    def test_generic_descriptions_are_not(self, text: str) -> None:
        assert concrete_references(text) == []

    @pytest.mark.parametrize(
        "text",
        [
            "untracked/scratch/ttl-60m/",
            "untracked/scratch/ttl-24h/<unix>-s-<YYYYMMDD>-<session id>/",
            "untracked/scratch/ttl-<limit>/<unix time>-<name>",
            "untracked/scratch/ttl-5m/<unix>-probe/out.txt",
            "make it in `untracked/scratch/ttl-1m`.",
        ],
    )
    def test_a_ttl_folder_is_scratch_generically_until_an_entry_is_named(self, text: str) -> None:
        # Plan 00665: the folder is the layout, the stamped segment after it is the entry.
        assert concrete_references(text) == []

    @pytest.mark.parametrize(
        "text",
        [
            "untracked/scratch/ttl-60m/1800000000-report.md",
            "see untracked/scratch/ttl-24h/1800000000-s-20270115-aaaa/notes.md",
        ],
    )
    def test_a_named_entry_in_a_ttl_folder_is_concrete(self, text: str) -> None:
        assert len(concrete_references(text)) == 1

    def test_the_remedy_names_the_ttl_layout(self) -> None:
        assert "untracked/scratch/ttl-<limit>/" in scratch_reference.REMEDY

    def test_line_numbers_are_reported(self) -> None:
        found = concrete_references("a\nb untracked/scratch/x1/y.md\n")
        assert found == [(2, "untracked/scratch/x1/y.md")]


class TestEdit:
    def test_a_new_concrete_reference_blocks_with_the_remedy(self, tmp_path: Path) -> None:
        findings = _edit(tmp_path, f"# P\n\n{_CONCRETE}\n")
        assert len(findings) == 1
        assert findings[0].severity is Severity.BLOCK
        assert "subagent-reports" in findings[0].remediation
        assert "remove the reference" in findings[0].remediation.lower()

    def test_a_reference_already_in_the_file_does_not_block(self, tmp_path: Path) -> None:
        text = f"# P\n\n{_CONCRETE}\n"
        assert _edit(tmp_path, text + "more\n", before=text) == []

    def test_generic_text_passes(self, tmp_path: Path) -> None:
        assert _edit(tmp_path, "Scratch lives under untracked/scratch/ and is swept.\n") == []

    def test_a_non_markdown_file_is_not_judged(self, tmp_path: Path) -> None:
        assert _edit(tmp_path, _CONCRETE, name="notes.txt") == []

    def test_an_untracked_file_is_not_judged(self, tmp_path: Path) -> None:
        assert _edit(tmp_path, _CONCRETE, name="untracked/scratch/mine/n.md") == []


class TestStaged:
    def _run(self, tmp_path: Path, staged: dict[str, str], head: dict[str, str]) -> list[Finding]:
        context = CheckContext(
            project_root=tmp_path,
            policy=DocumentationPolicy(),
            staged_documents=staged,
            gitfacts=cast("GitFactsBase", _Head(head)),
        )
        return _spec(CheckStage.STAGED).run(context)

    def test_an_added_reference_blocks(self, tmp_path: Path) -> None:
        findings = self._run(tmp_path, {_PLAN: _CONCRETE}, {})
        assert [finding.severity for finding in findings] == [Severity.BLOCK]
        assert findings[0].path == _PLAN

    def test_a_reference_already_in_head_does_not_block(self, tmp_path: Path) -> None:
        assert self._run(tmp_path, {_PLAN: _CONCRETE + "\nx"}, {_PLAN: _CONCRETE}) == []

    def test_a_clean_staged_doc_passes(self, tmp_path: Path) -> None:
        assert self._run(tmp_path, {_PLAN: "no refs"}, {}) == []


class TestSweep:
    def test_every_markdown_file_with_a_reference_is_advised(self, tmp_path: Path) -> None:
        (tmp_path / "CLAUDE/Plan/00001-x").mkdir(parents=True)
        (tmp_path / _PLAN).write_text(_CONCRETE)
        (tmp_path / "CLAUDE/Plan/00001-x/OK.md").write_text("fine")
        context = CheckContext(
            project_root=tmp_path,
            policy=DocumentationPolicy(),
            markdown_paths=(_PLAN, "CLAUDE/Plan/00001-x/OK.md", "untracked/scratch/m/n.md"),
        )
        findings = _spec(CheckStage.SWEEP).run(context)
        assert [(finding.path, finding.severity) for finding in findings] == [
            (_PLAN, Severity.ADVISE)
        ]
