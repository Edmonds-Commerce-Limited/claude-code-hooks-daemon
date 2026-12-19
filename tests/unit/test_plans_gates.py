"""The commit gates run by the ``plans`` verbs (Plan 00649, Task 2.2).

Real git in a scratch repository: the verbs' own commits never reach the
PreToolUse hooks, so each gate's check is exercised through ``commit_plans``.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import PlanWorkflowConfig
from claude_code_hooks_daemon.handlers.pre_tool_use.conflict_marker_commit_gate import (
    ConflictScanError,
)
from claude_code_hooks_daemon.plans_meta import (
    PlansError,
    PlansMeta,
    commit_plans,
    mount,
    push_plans,
)
from tests.support.git_fixtures import git_setup_timeout

_IDENTITY = ("user.email", "plans-tester@test.invalid"), ("user.name", "Plans Tester")
_SECRET_TERM = "zebra-quokka-7731"
_WORDS_FILE = ".claude/test-terms.txt"
_SECRET_OPTIONS = (
    "handlers:\n  pre_tool_use:\n    sensitive_content:\n      enabled: true\n"
    f"      options:\n        secret_word_list_path: {_WORDS_FILE}\n"
)


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=git_setup_timeout(),
    ).stdout


def _write_config(root: Path, body: str = "", plan_workflow: str = "") -> None:
    config = root / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        f'version: "2.0"\nplan_workflow:\n  enabled: true\n  storage: hybrid\n{plan_workflow}{body}'
    )


def _write_terms(root: Path) -> None:
    words = root / _WORDS_FILE
    words.parent.mkdir(parents=True, exist_ok=True)
    words.write_text(f"{_SECRET_TERM}\n")
    _write_config(root, _SECRET_OPTIONS)


@pytest.fixture
def meta(tmp_path: Path) -> PlansMeta:
    root = tmp_path / "proj"
    root.mkdir()
    _git(root, "init", "--quiet", "-b", "main")
    for key, value in _IDENTITY:
        _git(root, "config", key, value)
    (root / ".gitignore").write_text("/untracked/\n")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "init")
    result = PlansMeta.from_config(root, PlanWorkflowConfig.model_validate({"storage": "hybrid"}))
    mount(result)
    return result


def _plan_file(meta: PlansMeta, text: str, name: str = "00002-new") -> Path:
    folder = meta.worktree / name
    folder.mkdir(exist_ok=True)
    path = folder / "PLAN.md"
    path.write_text(text)
    return path


def _head(meta: PlansMeta) -> str:
    return _git(meta.worktree, "rev-parse", "HEAD").strip()


def _staged(meta: PlansMeta) -> str:
    return _git(meta.worktree, "diff", "--cached", "--name-only")


class TestCleanCommit:
    def test_a_clean_plan_commits(self, meta: PlansMeta) -> None:
        path = _plan_file(meta, "# Plan 00002: new\n\n**Status**: Not Started\n")
        assert commit_plans(meta, [path], "add plan") is not None


class TestConflictMarkerGate:
    def test_a_marker_denies_and_leaves_nothing_staged(self, meta: PlansMeta) -> None:
        before = _head(meta)
        path = _plan_file(meta, "text\n<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> other\n")
        with pytest.raises(PlansError, match="conflict marker"):
            commit_plans(meta, [path], "add plan")
        assert _head(meta) == before
        assert _staged(meta) == ""


class TestSensitiveContentGate:
    def test_secret_word_denies_without_printing_the_term(self, meta: PlansMeta) -> None:
        _write_terms(meta.project_root)
        before = _head(meta)
        path = _plan_file(meta, f"The value is {_SECRET_TERM}.\n")
        with pytest.raises(PlansError) as raised:
            commit_plans(meta, [path], "add plan")
        assert _SECRET_TERM not in str(raised.value)
        assert "secret word list" in str(raised.value)
        assert _head(meta) == before
        assert _staged(meta) == ""

    def test_secret_word_in_the_message_denies(self, meta: PlansMeta) -> None:
        _write_terms(meta.project_root)
        path = _plan_file(meta, "# Plan 00002: new\n")
        with pytest.raises(PlansError) as raised:
            commit_plans(meta, [path], f"about {_SECRET_TERM}")
        assert _SECRET_TERM not in str(raised.value)
        assert "commit message" in str(raised.value)

    def test_public_pattern_denies_naming_the_pattern_only(self, meta: PlansMeta) -> None:
        _write_config(
            meta.project_root,
            "handlers:\n  pre_tool_use:\n    sensitive_content:\n      enabled: true\n"
            "      options:\n        public_patterns:\n"
            "          - name: internal-token\n            pattern: 'TOKEN-[0-9]{6}'\n",
        )
        path = _plan_file(meta, "see TOKEN-123456 here\n")
        with pytest.raises(PlansError) as raised:
            commit_plans(meta, [path], "add plan")
        assert "internal-token" in str(raised.value)
        assert "TOKEN-123456" not in str(raised.value)


class TestStagedLintGate:
    def test_warn_mode_commits_and_reports(
        self, meta: PlansMeta, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = meta.worktree / "broken.py"
        path.write_text("def broken(:\n")
        assert commit_plans(meta, [path], "add file") is not None
        assert "broken.py" in capsys.readouterr().err

    def test_block_mode_denies(self, meta: PlansMeta) -> None:
        _write_config(
            meta.project_root,
            "handlers:\n  pre_tool_use:\n    staged_lint_gate:\n      enabled: true\n"
            "      options:\n        mode: block\n",
        )
        before = _head(meta)
        path = meta.worktree / "broken.py"
        path.write_text("def broken(:\n")
        with pytest.raises(PlansError, match="broken.py"):
            commit_plans(meta, [path], "add file")
        assert _head(meta) == before
        assert _staged(meta) == ""

    def test_configured_max_files_stands_the_check_down(self, meta: PlansMeta) -> None:
        _write_config(
            meta.project_root,
            "handlers:\n  pre_tool_use:\n    staged_lint_gate:\n      enabled: true\n"
            "      options:\n        mode: block\n        max_files: 1\n",
        )
        first = meta.worktree / "broken.py"
        second = meta.worktree / "also_broken.py"
        first.write_text("def broken(:\n")
        second.write_text("def broken(:\n")
        assert commit_plans(meta, [first, second], "add files") is not None


class TestPlanQaGate:
    def test_block_mode_denies_a_plan_folder_with_no_index_row(self, meta: PlansMeta) -> None:
        _write_config(meta.project_root, plan_workflow="  qa:\n    commit_gate_mode: block\n")
        before = _head(meta)
        path = _plan_file(meta, "# Plan 00002: new\n\n**Status**: Not Started\n")
        with pytest.raises(PlansError, match="plan QA"):
            commit_plans(meta, [path], "add plan")
        assert _head(meta) == before
        assert _staged(meta) == ""

    def test_warn_mode_commits_and_reports(
        self, meta: PlansMeta, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = _plan_file(meta, "# Plan 00002: new\n\n**Status**: Not Started\n")
        assert commit_plans(meta, [path], "add plan") is not None
        assert "plan QA" in capsys.readouterr().err

    def test_block_mode_accepts_a_plan_committed_with_its_index_row(self, meta: PlansMeta) -> None:
        _write_config(meta.project_root, plan_workflow="  qa:\n    commit_gate_mode: block\n")
        index = meta.worktree / "README.md"
        index.write_text(index.read_text() + "- [00002: new](00002-new/PLAN.md) - Not Started\n")
        path = _plan_file(meta, "# Plan 00002: new\n\n**Status**: Not Started\n")
        assert commit_plans(meta, [path, index], "add plan") is not None

    def test_block_mode_denies_a_collision_this_commit_creates(self, meta: PlansMeta) -> None:
        """The plan root is the worktree root ("."), and staged paths carry no prefix.

        A check that blames the commit only for plans it touches must still see
        ``00002-dup/PLAN.md`` as touching plan 2; read with a ``./`` prefix it saw
        nothing, and every commit-scoped finding on the meta side fell to advice.
        """
        _write_config(meta.project_root, plan_workflow="  qa:\n    commit_gate_mode: block\n")
        index = meta.worktree / "README.md"
        index.write_text(
            index.read_text()
            + "- [00002: new](00002-new/PLAN.md) - Not Started\n"
            + "- [00002: dup](00002-dup/PLAN.md) - Not Started\n"
        )
        first = _plan_file(meta, "# Plan 00002: new\n\n**Status**: Not Started\n")
        (first.parent / "JOURNAL").mkdir()
        _git(meta.worktree, "add", "--", str(first), str(index))
        _git(meta.worktree, "commit", "--quiet", "-m", "first plan, committed raw")
        before = _head(meta)
        second = _plan_file(meta, "# Plan 00002: dup\n\n**Status**: Not Started\n", "00002-dup")
        with pytest.raises(PlansError, match="no-new-collisions|claimed by multiple"):
            commit_plans(meta, [second], "add a colliding plan")
        assert _head(meta) == before


class TestPushGate:
    def _with_origin(self, meta: PlansMeta, tmp_path: Path) -> Path:
        origin = tmp_path / "origin.git"
        _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(origin))
        _git(meta.project_root, "remote", "add", "origin", str(origin))
        return origin

    def _raw_commit(self, meta: PlansMeta, text: str) -> None:
        path = _plan_file(meta, text)
        _git(meta.worktree, "add", "--", str(path))
        _git(meta.worktree, "commit", "--quiet", "-m", "raw commit")

    def test_push_refuses_a_secret_that_bypassed_the_commit_gate(
        self, meta: PlansMeta, tmp_path: Path
    ) -> None:
        origin = self._with_origin(meta, tmp_path)
        _write_terms(meta.project_root)
        self._raw_commit(meta, f"The value is {_SECRET_TERM}.\n")
        with pytest.raises(PlansError) as raised:
            push_plans(meta)
        assert _SECRET_TERM not in str(raised.value)
        assert "secret word list" in str(raised.value)
        assert _git(origin, "branch", "--list", "plans").strip() == ""

    def test_push_refuses_a_conflict_marker_that_bypassed_the_commit_gate(
        self, meta: PlansMeta, tmp_path: Path
    ) -> None:
        origin = self._with_origin(meta, tmp_path)
        self._raw_commit(meta, "text\n<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> other\n")
        with pytest.raises(PlansError, match="conflict marker"):
            push_plans(meta)
        assert _git(origin, "branch", "--list", "plans").strip() == ""

    def test_push_refuses_when_the_marker_scan_cannot_run(
        self, meta: PlansMeta, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        origin = self._with_origin(meta, tmp_path)

        def broken(*_args: object, **_kwargs: object) -> str:
            raise ConflictScanError("git grep failed")

        monkeypatch.setattr("claude_code_hooks_daemon.plans_gates.range_marker_report", broken)
        with pytest.raises(PlansError, match="could not run"):
            push_plans(meta)
        assert _git(origin, "branch", "--list", "plans").strip() == ""

    def test_push_refuses_when_the_gate_cannot_run(
        self, meta: PlansMeta, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        origin = self._with_origin(meta, tmp_path)

        def broken(*_args: object, **_kwargs: object) -> list[str]:
            raise RuntimeError("git diff failed")

        monkeypatch.setattr("claude_code_hooks_daemon.plans_gates.scan_range_additions", broken)
        with pytest.raises(PlansError, match="could not run"):
            push_plans(meta)
        assert _git(origin, "branch", "--list", "plans").strip() == ""

    def test_a_clean_push_goes_through(self, meta: PlansMeta, tmp_path: Path) -> None:
        origin = self._with_origin(meta, tmp_path)
        self._raw_commit(meta, "# Plan 00002: new\n")
        assert push_plans(meta).pushed is True
        assert "plans" in _git(origin, "branch", "--list", "plans")
