"""A worktree session may write into the MAIN checkout's scratch, and nowhere else outside its root.

Plan 00665 DESIGN-done-worktree-reap.md S1 and T1: scratch resolves to the main checkout through
the git common dir, so a session whose project root is a linked worktree writes its scratch
there. Containment must accept exactly that root and keep refusing every other path in the main
checkout. Red until S1 is built.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.project_containment import (
    ProjectContainmentHandler,
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


@pytest.fixture
def checkouts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """A main checkout and one linked worktree outside it (the #1099 shape)."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@example.invalid")
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q", "-b", "main")
    (main / "README.md").write_text("x\n", encoding="utf-8")
    _git(main, "add", "README.md")
    _git(main, "commit", "-q", "-m", "Initial commit")
    linked = tmp_path / "elsewhere" / "wt"
    _git(main, "worktree", "add", "-q", "-b", "wt", str(linked))
    return main, linked


@pytest.fixture(autouse=True)
def _reset() -> Any:
    reset_data_layer()
    yield
    reset_data_layer()


def _decide(project_root: Path, file_path: Path) -> Decision:
    with patch(
        "claude_code_hooks_daemon.core.project_context.ProjectContext.project_root",
        return_value=project_root,
    ):
        handler = ProjectContainmentHandler()
        hook_input = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(file_path), "content": "x"},
        }
        if not handler.matches(hook_input):
            return Decision.ALLOW
        return handler.handle(hook_input).decision


class TestAWorktreeSessionAndTheMainScratch:
    def test_a_write_into_the_main_checkouts_scratch_is_allowed(
        self, checkouts: tuple[Path, Path]
    ) -> None:
        main, linked = checkouts
        target = main / "untracked" / "scratch" / "s-20260101T000000Z-0000aaaa" / "notes.txt"

        assert _decide(linked, target) == Decision.ALLOW

    def test_a_write_anywhere_else_in_the_main_checkout_is_still_denied(
        self, checkouts: tuple[Path, Path]
    ) -> None:
        main, linked = checkouts

        assert _decide(linked, main / "src" / "module.py") == Decision.DENY
        assert _decide(linked, main / "untracked" / "other" / "f.txt") == Decision.DENY

    def test_a_scratch_root_of_an_unrelated_repository_is_still_denied(
        self, checkouts: tuple[Path, Path], tmp_path: Path
    ) -> None:
        _main, linked = checkouts

        assert (
            _decide(linked, tmp_path / "stranger" / "untracked" / "scratch" / "f.txt")
            == Decision.DENY
        )


def _decide_bash(project_root: Path, cwd: Path, command: str) -> Decision:
    with patch(
        "claude_code_hooks_daemon.core.project_context.ProjectContext.project_root",
        return_value=project_root,
    ):
        handler = ProjectContainmentHandler()
        hook_input = {
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "cwd": str(cwd),
        }
        if not handler.matches(hook_input):
            return Decision.ALLOW
        return handler.handle(hook_input).decision


class TestTheAllowanceNeverReachesPastTheMainCheckout:
    """Review of S1: the allowance is the main checkout's scratch, never where a link points."""

    def test_a_main_scratch_that_links_out_of_the_main_checkout_grants_nothing(
        self, checkouts: tuple[Path, Path], tmp_path: Path
    ) -> None:
        main, linked = checkouts
        outside = tmp_path / "outside"
        outside.mkdir()
        (main / "untracked").mkdir()
        (main / "untracked" / "scratch").symlink_to(outside, target_is_directory=True)

        assert (
            _decide(linked, main / "untracked" / "scratch" / "ttl-60m" / "1-x" / "f.txt")
            == Decision.DENY
        )
        assert _decide(linked, outside / "f.txt") == Decision.DENY

    def test_a_link_inside_the_main_scratch_to_outside_both_checkouts_is_denied(
        self, checkouts: tuple[Path, Path], tmp_path: Path
    ) -> None:
        main, linked = checkouts
        elsewhere = tmp_path / "etc"
        elsewhere.mkdir()
        entry = main / "untracked" / "scratch" / "ttl-60m"
        entry.mkdir(parents=True)
        (entry / "link").symlink_to(elsewhere, target_is_directory=True)

        assert _decide(linked, entry / "link" / "x") == Decision.DENY

    def test_a_relative_target_resolves_against_the_tool_calls_cwd(
        self, checkouts: tuple[Path, Path]
    ) -> None:
        main, linked = checkouts
        up = "../../main"

        assert (
            _decide_bash(linked, linked, f"echo hi > {up}/untracked/scratch/ttl-60m/1-x.txt")
            == Decision.ALLOW
        )
        assert _decide_bash(linked, linked, f"echo hi > {up}/src/x.py") == Decision.DENY
        assert (
            _decide_bash(main, main, "echo hi > untracked/scratch/ttl-60m/1-x.txt")
            == Decision.ALLOW
        )

    def test_a_root_spelled_through_a_link_is_compared_by_its_real_path(
        self, checkouts: tuple[Path, Path], tmp_path: Path
    ) -> None:
        main, linked = checkouts
        alias = tmp_path / "alias-wt"
        alias.symlink_to(linked, target_is_directory=True)

        assert (
            _decide(alias, main / "untracked" / "scratch" / "ttl-60m" / "1-x" / "f.txt")
            == Decision.ALLOW
        )
        assert _decide(alias, main / "src" / "module.py") == Decision.DENY

    @pytest.mark.parametrize("raised", [RuntimeError("boom"), subprocess.TimeoutExpired("git", 1)])
    def test_a_failing_proof_means_no_allowance_not_an_advisory_allow(
        self, checkouts: tuple[Path, Path], raised: Exception
    ) -> None:
        main, linked = checkouts
        with patch(
            "claude_code_hooks_daemon.handlers.pre_tool_use.project_containment.scratch_root_for",
            side_effect=raised,
        ):
            assert (
                _decide(linked, main / "untracked" / "scratch" / "ttl-60m" / "1-x" / "f.txt")
                == Decision.DENY
            )
            assert _decide(linked, main / "src" / "module.py") == Decision.DENY
