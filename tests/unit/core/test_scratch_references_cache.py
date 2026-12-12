"""One revision grep per run: the shared scan cache (Plan 00656 Task 2.11).

The sweep judged every root, every session sub-root and every other worktree with
its own ``git grep`` over the same revisions, and ran ``ls-remote`` once per root.
The cache answers what it can for certain and falls back to the full grep
otherwise; it must never change what a root's reference set says.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_references import ReferenceSet, build_references
from claude_code_hooks_daemon.core.scratch_repos import (
    ProjectGit,
    ScanCache,
    build_project_git,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from tests.support.scratch_tree import GitProject, build_git_project, commit_file, git

_ROOT = "untracked/scratch"
_SESSION = "untracked/scratch/sess"
_OTHER_SESSION = "untracked/scratch/sess2"
_SHA = "[0-9a-f]{40}"


class _Counter:
    """A git runner that counts the subprocesses it runs, by kind."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def __call__(
        self, cwd: Path, *args: str, timeout: float = 30.0, env: Mapping[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        return run_git(cwd, *args, timeout=timeout, env=env)

    def count(self, word: str) -> int:
        return sum(word in args for args in self.calls)

    def revision_greps(self) -> int:
        import re

        return sum(
            "grep" in args and any(re.fullmatch(_SHA, arg) for arg in args) for args in self.calls
        )

    def tree_greps(self) -> int:
        return self.count("grep") - self.revision_greps()


def _build(checkout: Path, counter: _Counter | None, cache: ScanCache | None) -> ProjectGit:
    return build_project_git(
        checkout,
        remote="origin",
        default_branch="main",
        runner=counter or run_git,
        scan_cache=cache,
    )


@pytest.fixture
def fixture(tmp_path: Path) -> tuple[GitProject, tuple[Path, Path, Path]]:
    """A project with an unmerged branch, a session sub-root's mentions and two worktrees."""
    gp = build_git_project(tmp_path)
    commit_file(
        gp.project,
        "docs/ref.md",
        "see untracked/scratch/a and untracked/scratch/sess/b\n"
        "the dir untracked/scratch/sess itself\n"
        "swallowed untracked/scratch/x/untracked/scratch/sess/inner\n"
        "odd untracked//scratch/./sess2/c.log and untracked/scratch/sess2\n",
    )
    git(gp.project, "push", "-q", "origin", "main")
    git(gp.project, "fetch", "-q", "origin")
    git(gp.project, "checkout", "-q", "-b", "feat")
    commit_file(
        gp.project, "docs/feat.md", "untracked/scratch/onbranch and untracked/scratch/sess/f\n"
    )
    git(gp.project, "checkout", "-q", "main")
    one = tmp_path / "wt1"
    two = tmp_path / "wt2"
    git(gp.project, "worktree", "add", "-q", "-b", "w1", str(one))
    git(gp.project, "worktree", "add", "-q", "-b", "w2", str(two))
    (one / "docs" / "ref.md").write_text("uncommitted untracked/scratch/dirty/x\n")
    git(two, "checkout", "-q", "--detach")
    commit_file(two, "docs/two.md", "untracked/scratch/only-in-two\n")
    return gp, (gp.project, one, two)


_ROOTS = (_ROOT, _SESSION, _OTHER_SESSION)


class TestCallCount:
    def test_one_revision_grep_one_tree_grep_per_checkout_and_one_ls_remote(
        self, fixture: tuple[GitProject, tuple[Path, Path, Path]]
    ) -> None:
        _, checkouts = fixture
        counter = _Counter()
        cache = ScanCache()
        for checkout in checkouts:
            project = _build(checkout, counter, cache)
            for root in _ROOTS:
                assert build_references(project, root).unknown == ""
        assert counter.count("ls-remote") == 1
        # The detached worktree's own commit is the one revision nobody else searched.
        assert counter.revision_greps() == 2
        # The working tree is never shared: every root reads it fresh.
        assert counter.tree_greps() == len(checkouts) * len(_ROOTS)

    def test_without_a_cache_every_root_and_checkout_runs_its_own(
        self, fixture: tuple[GitProject, tuple[Path, Path, Path]]
    ) -> None:
        _, checkouts = fixture
        counter = _Counter()
        for checkout in checkouts:
            project = _build(checkout, counter, None)
            for root in _ROOTS:
                build_references(project, root)
        assert counter.count("ls-remote") == len(checkouts)
        assert counter.revision_greps() == len(checkouts) * len(_ROOTS)
        assert counter.tree_greps() == len(checkouts) * len(_ROOTS)


class TestEquivalence:
    def test_the_cached_path_names_the_same_entries_as_the_per_root_path(
        self, fixture: tuple[GitProject, tuple[Path, Path, Path]]
    ) -> None:
        _, checkouts = fixture
        cache = ScanCache()
        compared = 0
        for checkout in checkouts:
            shared = _build(checkout, None, cache)
            alone = _build(checkout, None, None)
            for root in _ROOTS:
                cached = build_references(shared, root)
                plain = build_references(alone, root)
                assert cached.unknown == plain.unknown == ""
                assert _referenced(cached) == _referenced(plain)
                assert cached == plain
                compared += 1
        assert compared == 9

    def test_the_fixture_really_exercises_the_paths_it_claims(
        self, fixture: tuple[GitProject, tuple[Path, Path, Path]]
    ) -> None:
        _, (project, one, two) = fixture
        cache = ScanCache()
        top = build_references(_build(project, None, cache), _ROOT)
        assert {"a", "x", "onbranch", "sess", "sess2"} <= set(top.sites)
        session = build_references(_build(project, None, cache), _SESSION)
        assert "inner" in session.sites
        assert session.root_sites
        assert "dirty" in build_references(_build(one, None, cache), _ROOT).sites
        assert "only-in-two" in build_references(_build(two, None, cache), _ROOT).sites


def _referenced(refs: ReferenceSet) -> set[str]:
    return set(refs.sites) | ({"<root>"} if refs.root_sites else set())


class TestFallback:
    def test_a_root_the_cache_cannot_speak_for_runs_the_full_grep(
        self, fixture: tuple[GitProject, tuple[Path, Path, Path]]
    ) -> None:
        _, (project, _, _) = fixture
        counter = _Counter()
        cache = ScanCache()
        shared = _build(project, counter, cache)
        build_references(shared, _SESSION)
        before = counter.revision_greps()
        # A sibling of the cached root is not a sub-root of it: its own pattern, its own grep.
        build_references(shared, "untracked/other")
        assert counter.revision_greps() == before + 1

    def test_a_revision_the_cache_has_not_searched_is_grepped(
        self, fixture: tuple[GitProject, tuple[Path, Path, Path]]
    ) -> None:
        _, (project, _, two) = fixture
        counter = _Counter()
        cache = ScanCache()
        build_references(_build(project, counter, cache), _ROOT)
        assert counter.revision_greps() == 1
        again = _build(two, counter, cache)
        assert build_references(again, _ROOT).for_entry("only-in-two").sites
        assert counter.revision_greps() == 2

    def test_a_sub_root_is_answered_from_a_parent_only_for_the_same_revisions(
        self, fixture: tuple[GitProject, tuple[Path, Path, Path]]
    ) -> None:
        _, (project, _, two) = fixture
        counter = _Counter()
        cache = ScanCache()
        build_references(_build(project, counter, cache), _ROOT)
        before = counter.revision_greps()
        # The detached commit was never searched for the parent, so the sub-root greps it.
        build_references(_build(two, counter, cache), _SESSION)
        assert counter.revision_greps() == before + 1

    def test_an_unreadable_scope_runs_the_full_grep_every_time(
        self, fixture: tuple[GitProject, tuple[Path, Path, Path]]
    ) -> None:
        _, (project, _, _) = fixture
        counter = _Counter()

        def runner(
            cwd: Path, *args: str, timeout: float = 30.0, env: Mapping[str, str] | None = None
        ) -> subprocess.CompletedProcess[str]:
            if "--git-common-dir" in args:
                return subprocess.CompletedProcess(["git", *args], 128, "", "no")
            return counter(cwd, *args, timeout=timeout, env=env)

        shared = build_project_git(
            project,
            remote="origin",
            default_branch="main",
            runner=runner,
            scan_cache=ScanCache(),
        )
        build_references(shared, _ROOT)
        build_references(shared, _SESSION)
        assert counter.revision_greps() == 2


class TestKeepWins:
    def test_a_reference_written_into_the_tree_between_two_roots_is_seen(
        self, fixture: tuple[GitProject, tuple[Path, Path, Path]]
    ) -> None:
        """Only revision hits are shared; the working tree is read fresh for every root."""
        _, (project, _, _) = fixture
        shared = _build(project, None, ScanCache())
        assert "late" not in build_references(shared, _ROOT).sites
        (project / "docs" / "ref.md").write_text("fresh untracked/scratch/sess/late\n")
        assert "late" in build_references(shared, _SESSION).sites

    def test_the_tree_is_grepped_for_every_root(
        self, fixture: tuple[GitProject, tuple[Path, Path, Path]]
    ) -> None:
        _, (project, _, _) = fixture
        counter = _Counter()
        shared = _build(project, counter, ScanCache())
        for root in _ROOTS:
            build_references(shared, root)
        assert counter.tree_greps() == len(_ROOTS)
        assert counter.revision_greps() == 1
