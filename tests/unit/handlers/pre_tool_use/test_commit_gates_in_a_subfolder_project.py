"""A project below the top of its repository is judged like one at the top (ledger 00474 N998).

``app/.claude/hooks-daemon.yaml`` makes ``app`` the project of a repository that holds
more than it. Git names paths from the repository's top, the gates from the project's
root, and a commit may run in either place or beside the project.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from tests.support.done_worktree import git, git_environment, write

from claude_code_hooks_daemon.config.models import PlanWorkflowQaConfig
from claude_code_hooks_daemon.core import Decision, GatingResult, ProjectContext
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.docs_qa.policy import DocumentationPolicy, DocumentationQaPolicy
from claude_code_hooks_daemon.handlers.pre_tool_use.docs_qa_commit_gate import (
    DocsQaCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.expected_version_commit_gate import (
    ExpectedVersionCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.guard_config_commit_gate import (
    GuardConfigCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.plan_qa_commit_gate import (
    PlanQaCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.remote_docs_commit_gate import (
    RemoteDocsCommitGateHandler,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.staged_lint_gate import StagedLintGateHandler
from claude_code_hooks_daemon.utils.git_commit_parsing import read_commit_form
from claude_code_hooks_daemon.utils.git_facts import WORKING_TREE, GitFactsBase, commit_facts
from claude_code_hooks_daemon.utils.staging_simulation import simulated_staging

_BROKEN = "def broken(\n"
_DOCUMENT = "remote-docs/example.com/page.md"
_CONFIG = ".claude/hooks-daemon.yaml"
_AHEAD = 'daemon:\n  expected_version: "3.73.1"\nbranches:\n  home: main\n'


@pytest.fixture
def repository(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    git_environment(monkeypatch, tmp_path)
    root = tmp_path / "repository"
    root.mkdir()
    git(root, "init", "--quiet", "-b", "main")
    for name in ("app/kept.txt", "beside/kept.txt", "app/moved.txt"):
        write(root / name, f"{name}\n" * 5)
    git(root, "add", ".")
    git(root, "commit", "--quiet", "-m", "first")
    return root


@pytest.fixture
def project(monkeypatch: pytest.MonkeyPatch, repository: Path) -> Path:
    reset_data_layer()
    root = repository / "app"
    monkeypatch.setattr(ProjectContext, "project_root", lambda: root)
    return root


def _payload(command: str, cwd: Path) -> dict[str, object]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _said(result: GatingResult) -> str:
    return "\n".join([result.reason or "", *result.context])


def _lint(command: str, cwd: Path) -> GatingResult:
    return StagedLintGateHandler().handle(_payload(command, cwd))


def _remote_docs(command: str, cwd: Path) -> GatingResult:
    return RemoteDocsCommitGateHandler().handle(_payload(command, cwd))


def _pin(command: str, cwd: Path) -> GatingResult:
    return ExpectedVersionCommitGateHandler().handle(_payload(command, cwd))


#: Each gate with a file of the project it has something to say about.
_GATES = pytest.mark.parametrize(
    ("judge", "name", "text", "named"),
    [
        (_lint, "broken.py", _BROKEN, "broken.py"),
        (_remote_docs, _DOCUMENT, "# no provenance\n", _DOCUMENT),
        (_pin, _CONFIG, _AHEAD, "branches.home"),
    ],
    ids=["lint", "remote-docs", "pin"],
)
_Judge = Callable[[str, Path], GatingResult]


@_GATES
class TestEachGate:
    @pytest.mark.parametrize("place", ["app", ".", "beside"])
    def test_a_staged_file_is_judged(
        self,
        repository: Path,
        project: Path,
        judge: _Judge,
        name: str,
        text: str,
        named: str,
        place: str,
    ) -> None:
        write(project / name, text)
        git(project, "add", name)
        assert named in _said(judge("git commit -m x", repository / place))

    @pytest.mark.parametrize(
        ("command", "place"),
        [
            ("git add {name} && git commit -m x", "app"),
            ("git add app/{name} && git commit -m x", "."),
            ("cd app && git add {name} && git commit -m x", "."),
            ("cd .. && git add -A && git commit -m x", "beside"),
        ],
    )
    def test_a_file_the_same_command_stages_is_judged(
        self,
        repository: Path,
        project: Path,
        judge: _Judge,
        name: str,
        text: str,
        named: str,
        command: str,
        place: str,
    ) -> None:
        write(project / name, text)
        told = command.format(name=name)
        assert named in _said(judge(told, repository / place))

    @pytest.mark.parametrize(
        ("command", "place"),
        [("git commit -m x -- app/{name}", "."), ("git commit -m x -- {name}", "app")],
    )
    def test_a_named_file_is_judged(
        self,
        repository: Path,
        project: Path,
        judge: _Judge,
        name: str,
        text: str,
        named: str,
        command: str,
        place: str,
    ) -> None:
        write(project / name, "")
        git(project, "add", name)
        write(project / name, text)
        assert named in _said(judge(command.format(name=name), repository / place))

    def test_the_same_file_beside_the_project_is_not(
        self, repository: Path, project: Path, judge: _Judge, name: str, text: str, named: str
    ) -> None:
        for place in ("beside", "."):
            write(repository / place / name, text)
        git(repository, "add", ".")
        result = judge("git commit -m x", repository)
        assert result.decision == Decision.ALLOW
        assert not result.context

    def test_a_linked_worktree_is_judged(
        self,
        repository: Path,
        project: Path,
        tmp_path: Path,
        judge: _Judge,
        name: str,
        text: str,
        named: str,
    ) -> None:
        where = tmp_path / "elsewhere"
        git(repository, "worktree", "add", "--quiet", "-b", "topic", str(where))
        write(where / "app" / name, text)
        git(where, "add", ".")
        assert named in _said(judge(f"git -C {where} commit -m x", project))

    def test_another_repository_is_left_alone(
        self, project: Path, tmp_path: Path, judge: _Judge, name: str, text: str, named: str
    ) -> None:
        other = tmp_path / "other"
        other.mkdir()
        git(other, "init", "--quiet", "-b", "main")
        write(other / name, text)
        write(other / "app" / name, text)
        git(other, "add", ".")
        result = judge(f"git -C {other} commit -m x", project)
        assert result.decision == Decision.ALLOW
        assert not result.context


@pytest.mark.parametrize("place", ["app", "."])
def test_the_docs_gate_reads_the_projects_documents(
    repository: Path, project: Path, monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    seen: list[dict[str, str]] = []
    handler = DocsQaCommitGateHandler()
    handler._documentation = DocumentationPolicy(
        enabled=True, qa=DocumentationQaPolicy(commit_gate_mode="block")
    )
    monkeypatch.setattr(
        "claude_code_hooks_daemon.handlers.pre_tool_use.docs_qa_commit_gate.run_stage",
        lambda _stage, context: seen.append(dict(context.staged_documents)) or [],
    )
    write(project / "CLAUDE.md", "# mine\n")
    write(repository / "CLAUDE.md", "# not mine\n")
    git(repository, "add", ".")
    handler.handle(_payload("git commit -m x", repository / place))
    assert seen == [{"CLAUDE.md": "# mine\n"}]


@pytest.mark.parametrize("place", ["app", "."])
def test_the_plan_gate_reads_the_projects_plans(
    repository: Path, project: Path, monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    seen: list[list[str]] = []
    handler = PlanQaCommitGateHandler()
    handler._track_plans_in_project = "CLAUDE/Plan"
    handler._plan_qa = PlanWorkflowQaConfig(commit_gate_mode="block")
    monkeypatch.setattr(
        "claude_code_hooks_daemon.handlers.pre_tool_use.plan_qa_commit_gate.run_stage",
        lambda _stage, context: seen.append(
            [change.path for change in context.gitfacts.staged_changes()]
        )
        or [],
    )
    write(project / "CLAUDE/Plan/README.md", "# Plans\n")
    write(project / "CLAUDE/Plan/00001-first/PLAN.md", "# Plan 00001: first\n")
    write(repository / "CLAUDE/Plan/00002-other/PLAN.md", "# Plan 00002: other\n")
    git(repository, "add", ".")
    handler.handle(_payload("git commit -m x", repository / place))
    assert seen == [["CLAUDE/Plan/00001-first/PLAN.md", "CLAUDE/Plan/README.md"]]


class TestTheFacts:
    """Every path in and out of the facts is the project's."""

    def test_a_bare_commit(self, repository: Path, project: Path) -> None:
        write(project / "kept.txt", "changed\n")
        write(repository / "beside/kept.txt", "changed\n")
        git(repository, "add", ".")
        facts = GitFactsBase(project)
        assert [change.path for change in facts.staged_changes()] == ["kept.txt"]
        assert facts.staged_file_text("kept.txt") == facts.recorded_text("kept.txt") == "changed\n"
        assert facts.head_file_text("kept.txt") == "app/kept.txt\n" * 5
        assert facts.head_file_text("beside/kept.txt") is None
        assert facts.last_commit_date("kept.txt") is not None
        listing = facts.index_listing(".")
        assert listing is not None
        assert sorted(listing) == ["kept.txt", "moved.txt"]
        assert facts.index_texts(listing, ["kept.txt"]) == {"kept.txt": "changed\n"}

    def test_a_file_moved_out_of_the_project_is_gone_from_it(
        self, repository: Path, project: Path
    ) -> None:
        git(repository, "mv", "app/moved.txt", "beside/moved.txt")
        (change,) = GitFactsBase(project).staged_changes()
        assert (change.status, change.path) == ("D", "moved.txt")

    @pytest.mark.parametrize("place", ["app", "."])
    def test_a_pathspec_commit(self, repository: Path, project: Path, place: str) -> None:
        write(project / "kept.txt", "on disk\n")
        write(project / "moved.txt", "not named\n")
        name = "kept.txt" if place == "app" else "app/kept.txt"
        reading = read_commit_form(f"git commit -m x -- {name}")
        facts = commit_facts(reading, project, repository / place)
        assert [change.path for change in facts.staged_changes()] == ["kept.txt"]
        assert facts.named_paths() == frozenset({"kept.txt"})
        assert facts.recorded_text("kept.txt") == "on disk\n"
        listing = facts.index_listing(".")
        assert listing is not None
        assert listing["kept.txt"] == WORKING_TREE
        assert listing["moved.txt"] != WORKING_TREE

    def test_a_pathspec_beside_the_project_changes_nothing_in_it(
        self, repository: Path, project: Path
    ) -> None:
        write(repository / "beside/kept.txt", "on disk\n")
        write(project / "kept.txt", "staged, not named\n")
        git(project, "add", "kept.txt")
        reading = read_commit_form("git commit -m x -- beside/kept.txt")
        facts = commit_facts(reading, project, repository)
        assert facts.staged_changes() == ()
        assert facts.named_paths() == frozenset()

    def test_a_commit_of_all_tracked_changes(self, repository: Path, project: Path) -> None:
        write(project / "kept.txt", "on disk\n")
        reading = read_commit_form("git commit -am x")
        with simulated_staging(reading, repository, project, include_tracked_changes=True) as env:
            facts = commit_facts(reading, project, repository, index_env=env)
            assert [change.path for change in facts.staged_changes()] == ["kept.txt"]


@pytest.mark.parametrize(
    ("command", "place", "staged", "named"),
    [
        ("git commit -m x", "beside", True, True),
        ("git commit -am x", ".", False, True),
        ("git commit -m x -- app", ".", False, True),
        ("git commit -m x -- .claude", "app", False, True),
        ("git commit -m x -- ../app/.claude", "beside", False, True),
        ("git commit -m x -- :/app/.claude", "beside", False, True),
        ("git commit -m x -- kept.txt", "beside", True, False),
        ("git commit -m x -- .claude", ".", True, False),
    ],
)
def test_a_weakened_guard_config_is_named(
    repository: Path,
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    place: str,
    staged: bool,
    named: bool,
) -> None:
    config = "handlers:\n  pre_tool_use:\n    sed_blocker:\n      enabled: {}\n"
    write(project / _CONFIG, config.format("true"))
    git(project, "add", _CONFIG)
    git(project, "commit", "--quiet", "-m", "config")
    write(project / _CONFIG, config.format("false"))
    if staged:
        git(project, "add", _CONFIG)
    monkeypatch.setattr(ProjectContext, "is_initialized", lambda: True)
    result = GuardConfigCommitGateHandler().handle(_payload(command, repository / place))
    assert ("sed_blocker" in _said(result)) is named
