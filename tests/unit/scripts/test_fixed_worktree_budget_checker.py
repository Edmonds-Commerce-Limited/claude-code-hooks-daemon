"""Tests for scripts/qa/check_fixed_worktree_budget.py (class: fixed budget on a load-scaled subprocess)."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "qa"))
import check_fixed_worktree_budget as checker

_SCAN_ROOT = checker._DEFAULT_SCAN_ROOT


def _scan(tmp_path: Path, code: str) -> list[checker.Violation]:
    module = tmp_path / "mod.py"
    module.write_text(textwrap.dedent(code), encoding="utf-8")
    violations, _ = checker.scan_file(module, tmp_path)
    return violations


class TestDetectsTheClass:
    def test_fixed_budget_on_worktree_add_is_reported(self, tmp_path: Path) -> None:
        found = _scan(
            tmp_path,
            """
            def add(cwd, path):
                run_git(cwd, "worktree", "add", str(path), timeout=Timeout.GIT_WORKTREE)
            """,
        )
        assert [v.function for v in found] == ["add"]

    def test_a_missing_timeout_is_reported(self, tmp_path: Path) -> None:
        found = _scan(
            tmp_path,
            """
            def remove(cwd, path):
                run_git(cwd, "worktree", "remove", str(path))
            """,
        )
        assert len(found) == 1

    def test_a_failure_path_call_beside_the_verb_is_reported(self, tmp_path: Path) -> None:
        found = _scan(
            tmp_path,
            """
            def undo(cwd, path):
                steps = [("worktree", "remove", "--force", str(path))]
                for args in steps:
                    run_git(cwd, *args, timeout=Timeout.GIT_WORKTREE_CLEANUP)
            """,
        )
        assert len(found) == 1

    def test_injected_runner_name_is_reported(self, tmp_path: Path) -> None:
        found = _scan(
            tmp_path,
            """
            def reap(run_fn, root, path):
                run_fn(root, "worktree", "remove", str(path), timeout=300)
            """,
        )
        assert len(found) == 1


class TestAcceptsTheFix:
    def test_scaled_budget_passes(self, tmp_path: Path) -> None:
        assert not _scan(
            tmp_path,
            """
            def add(cwd, path):
                run_git(cwd, "worktree", "add", str(path),
                        timeout=scaled_timeout(Timeout.GIT_WORKTREE, Timeout.GIT_WORKTREE_ADD_MAX))
            """,
        )

    def test_scaling_inside_a_wrapper_call_passes(self, tmp_path: Path) -> None:
        assert not _scan(
            tmp_path,
            """
            def remove(cwd, clock):
                args = ("worktree", "remove")
                run_git(cwd, *args, timeout=clock.timeout(scaled_timeout(30, 120), "step"))
            """,
        )

    def test_a_function_that_does_not_write_a_worktree_is_ignored(self, tmp_path: Path) -> None:
        assert not _scan(
            tmp_path,
            """
            def listing(cwd):
                run_git(cwd, "worktree", "list", "--porcelain")
            """,
        )


class TestWrapperTrustIsKeyedByFile:
    _CODE = """
        def _remote_budget():
            return 5

        def sync(cwd):
            run_git(cwd, "fetch", "x", timeout=_remote_budget())
        """

    def test_a_same_named_function_in_another_file_is_not_trusted(self, tmp_path: Path) -> None:
        assert len(_scan(tmp_path, self._CODE)) == 1

    def test_the_wrapper_in_its_real_file_is_trusted(self, tmp_path: Path) -> None:
        module = tmp_path / "core" / "active_wip.py"
        module.parent.mkdir()
        module.write_text(textwrap.dedent(self._CODE), encoding="utf-8")
        violations, _ = checker.scan_file(module, tmp_path)
        assert violations == []

    def test_a_wrapper_imported_from_its_real_file_is_trusted(self, tmp_path: Path) -> None:
        assert not _scan(
            tmp_path,
            """
            from claude_code_hooks_daemon.utils.load_scaling import branch_metadata_timeout

            def sync(cwd):
                run_git(cwd, "fetch", "x", timeout=branch_metadata_timeout())
            """,
        )

    def test_a_wrapper_defined_locally_under_the_wrong_file_is_not_trusted(
        self, tmp_path: Path
    ) -> None:
        assert _scan(
            tmp_path,
            """
            def branch_metadata_timeout():
                return 5

            def sync(cwd):
                run_git(cwd, "fetch", "x", timeout=branch_metadata_timeout())
            """,
        )


class TestSingleVerbCalls:
    @pytest.mark.parametrize("verb", ["commit", "fetch", "push"])
    def test_a_fixed_budget_on_a_hard_failing_verb_is_reported(
        self, tmp_path: Path, verb: str
    ) -> None:
        found = _scan(
            tmp_path,
            f"""
            def sync(cwd):
                run_git(cwd, "status")
                run_git(cwd, "{verb}", "x", timeout=Timeout.GIT_FETCH_SESSION)
            """,
        )
        assert len(found) == 1

    @pytest.mark.parametrize(
        ("words", "count"),
        [
            ('"cat-file", "commit", "HEAD"', 0),
            ('"-C", other, "commit", "x"', 1),
            ('"-c", "a.b=c", "commit", "x"', 1),
        ],
    )
    def test_only_the_subcommand_is_the_verb(self, tmp_path: Path, words: str, count: int) -> None:
        code = f"""
            def read(cwd, other):
                run_git(cwd, {words})
            """
        assert len(_scan(tmp_path, code)) == count

    def test_a_scaled_verb_call_passes_and_its_neighbours_are_not_judged(
        self, tmp_path: Path
    ) -> None:
        assert not _scan(
            tmp_path,
            """
            def sync(cwd):
                run_git(cwd, "status")
                run_git(cwd, "push", "x", timeout=scaled_timeout(30, 120))
            """,
        )


class TestTheRepositoryIsClean:
    def test_no_fixed_budget_remains_on_a_worktree_write(self) -> None:
        violations, rotted = checker.scan_tree(_SCAN_ROOT)
        assert [(v.file, v.line) for v in violations] == []
        assert rotted == []
