"""The merge report ends within a time of its own, says so, and runs behind the other handlers."""

import time
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from tests.unit.handlers.post_tool_use.test_merge_qa_report import (
    _bash,
    _git,
    _handler,
    _patched_root,
    _patched_untracked,
    _scaffold_docs_repo,
    _scaffold_plan_repo,
    _warm_docs_index,
)

from claude_code_hooks_daemon.config.models import PlanWorkflowQaConfig
from claude_code_hooks_daemon.constants import Priority
from claude_code_hooks_daemon.docs_qa import corpus as corpus_module
from claude_code_hooks_daemon.docs_qa.context import sweep_context as docs_sweep_context
from claude_code_hooks_daemon.docs_qa.corpus import build_and_save_corpus, load_cached_corpus
from claude_code_hooks_daemon.docs_qa.policy import DocumentationPolicy
from claude_code_hooks_daemon.docs_qa.runner import run_stage as run_docs_stage
from claude_code_hooks_daemon.docs_qa.types import CheckStage
from claude_code_hooks_daemon.handlers.post_tool_use import merge_qa_report
from claude_code_hooks_daemon.plan_qa.context import sweep_context as plan_sweep_context
from claude_code_hooks_daemon.plan_qa.runner import run_stage as run_plan_stage
from claude_code_hooks_daemon.plan_qa.types import Stage
from claude_code_hooks_daemon.utils.evaluation_clock import (
    EvaluationDeadlineError,
    evaluation_deadline,
)

_INCOMPLETE = "incomplete"
_PAST = -1.0


def _merge_a_broken_plan_folder(root: Path) -> None:
    _git(root, "checkout", "-b", "feature")
    folder = root / "CLAUDE" / "Plan" / "00002-second" / "JOURNAL"
    folder.mkdir(parents=True)
    (folder / "note.md").write_text("# no plan here\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "add")
    _git(root, "checkout", "main")
    _git(root, "merge", "--no-ff", "-m", "merge", "feature")


def _merge_a_document(root: Path) -> None:
    _git(root, "checkout", "-b", "feature")
    (root / "CLAUDE" / "Y.md").write_text("[gone](missing.md)\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-m", "add")
    _git(root, "checkout", "main")
    _git(root, "merge", "--no-ff", "-m", "merge", "feature")


def test_the_report_runs_behind_the_other_handlers_of_a_merge() -> None:
    others = (
        Priority.DAEMON_SYNC_AFTER_MERGE,
        Priority.CLEANUP_AFTER_MERGE,
        Priority.BRANCH_TOUCH_RECORDER,
        Priority.EVACUATION_RECORDER,
        Priority.CI_STATE_READING,
    )
    assert max(others) < Priority.MERGE_QA_REPORT


def test_a_plan_report_out_of_time_says_that_it_is_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _scaffold_plan_repo(tmp_path)
    _merge_a_broken_plan_folder(root)
    monkeypatch.setattr(merge_qa_report, "_REPORT_SECONDS", _PAST)
    with _patched_root(root):
        result = _handler().handle(_bash("git merge feature", str(root)))
    text = "\n".join(result.context)
    assert _INCOMPLETE in text
    assert "plan-qa" in text


def test_a_docs_report_out_of_time_says_that_it_is_incomplete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _scaffold_docs_repo(tmp_path)
    untracked = tmp_path / "untracked"
    _warm_docs_index(root, untracked)
    _merge_a_document(root)
    monkeypatch.setattr(merge_qa_report, "_REPORT_SECONDS", _PAST)
    handler = _handler(plan_dir_rel=None, docs_policy=DocumentationPolicy(enabled=True))
    with _patched_root(root), _patched_untracked(untracked):
        result = handler.handle(_bash("git merge feature", str(root)))
    text = "\n".join(result.context)
    assert _INCOMPLETE in text
    assert "docs-qa" in text


def test_a_report_in_time_does_not_say_so(tmp_path: Path) -> None:
    root = _scaffold_plan_repo(tmp_path)
    _merge_a_broken_plan_folder(root)
    with _patched_root(root):
        result = _handler().handle(_bash("git merge feature", str(root)))
    text = "\n".join(result.context)
    assert "00002-second" in text
    assert _INCOMPLETE not in text


def test_an_interrupted_index_keeps_what_was_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _scaffold_docs_repo(tmp_path)
    policy = DocumentationPolicy(enabled=True)
    index = tmp_path / "index.json"
    build_and_save_corpus(root, policy, index)
    for name in ("Y.md", "Z.md"):
        (root / "CLAUDE" / name).write_text(f"# {name}\n")
    read: list[str] = []
    derive = corpus_module._derive_record

    def one_then_late(rel_path: str, *rest: Any) -> Any:
        read.append(rel_path)
        clock[0] = time.monotonic() + 1000.0
        return derive(rel_path, *rest)

    clock = [0.0]
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: max(real(), clock[0]))
    monkeypatch.setattr(corpus_module, "_derive_record", one_then_late)
    with evaluation_deadline(real() + 500.0), pytest.raises(EvaluationDeadlineError):
        build_and_save_corpus(root, policy, index)
    held = load_cached_corpus(root, index)
    assert held is not None
    assert len(read) == 1
    assert set(held.documents) == {"CLAUDE/X.md", *read}


def test_each_sweep_stops_at_a_bound_deadline(tmp_path: Path) -> None:
    root = _scaffold_plan_repo(tmp_path)
    policy = DocumentationPolicy(enabled=True)
    index = tmp_path / "index.json"
    corpus = build_and_save_corpus(root, policy, index)
    plans = plan_sweep_context(
        project_root=root,
        plan_dir_rel="CLAUDE/Plan",
        policy=PlanWorkflowQaConfig(),
        today=date.today(),
    )
    docs = docs_sweep_context(project_root=root, policy=policy, corpus=corpus)
    with evaluation_deadline(time.monotonic() + _PAST):
        with pytest.raises(EvaluationDeadlineError):
            run_plan_stage(Stage.SWEEP, plans)
        with pytest.raises(EvaluationDeadlineError):
            run_docs_stage(CheckStage.SWEEP, docs)
        with pytest.raises(EvaluationDeadlineError):
            build_and_save_corpus(root, policy, index)
