"""Tests for the first-class GitRepo utility (Plan 00113).

GitRepo is the single home for the git operations the daemon needs:
resolve the enclosing repo of a path, and read/write ``git config --local``
values. These tests init real git repos in tmp_path so the production
subprocess path is exercised.

Every repo comes from the shared ``tmp_git_repo`` fixture (``tests/conftest.py``):
a local identity, signing off, and one committed ``tracked.txt``. Plan 00252
Task 2.3 retired the file-local ``_git_init``/``_give_identity`` helpers so
this file states no git premise of its own — the fixture is where the premise
lives, and the session-wide ``hermetic_git_environment`` is what makes a
missing one fail locally rather than only in CI.
"""

import os
import subprocess
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.git_repo import (
    GIT_CANCELLED,
    GIT_TIMED_OUT,
    PROCESS_UNAVAILABLE,
    RELOCATING_VARIABLES,
    GitRepo,
    IsolatedGitEnv,
    git_deadline,
    git_visible_paths,
    read_blobs,
    run_git,
    run_git_records,
    run_ssh_config,
)
from tests.load_scaling import scaled_seconds
from tests.support.git_fixtures import git_setup_timeout

_KEY = "hooksdaemon.testValue"
_SHORT_TIMEOUT = 0.3


def _nested_repo(outer: Path) -> Path:
    """Init a second repo INSIDE ``outer`` — the one shape the fixture cannot give.

    It only ever resolves paths, never commits, so no identity is needed.
    """
    inner = outer / "vendor" / "lib"
    inner.mkdir(parents=True)
    subprocess.run(
        ["git", "init", str(inner)],
        capture_output=True,
        check=True,
        timeout=git_setup_timeout(),
    )
    return inner


def _git_init(root: Path) -> None:
    """Init a repo at ``root`` with an identity, so it can commit."""
    subprocess.run(["git", "init", str(root)], capture_output=True, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"], cwd=root, capture_output=True, check=True
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"], cwd=root, capture_output=True, check=True
    )


class TestResolveFor:
    def test_resolves_repo_for_path_inside(self, tmp_git_repo: Path) -> None:
        resolved = GitRepo.resolve_for(tmp_git_repo / "src" / "x.py")
        assert resolved is not None
        assert resolved.root.resolve() == tmp_git_repo.resolve()

    def test_resolves_for_target_that_does_not_exist_yet(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / "CLAUDE" / "Plan").mkdir(parents=True)
        target = tmp_git_repo / "CLAUDE" / "Plan" / "00042-not-created/PLAN.md"
        resolved = GitRepo.resolve_for(target)
        assert resolved is not None
        assert resolved.root.resolve() == tmp_git_repo.resolve()

    def test_resolves_nested_repo_not_outer(self, tmp_git_repo: Path) -> None:
        inner = _nested_repo(tmp_git_repo)
        resolved = GitRepo.resolve_for(inner / "a/b.py")
        assert resolved is not None
        assert resolved.root.resolve() == inner.resolve()
        assert resolved.root.resolve() != tmp_git_repo.resolve()

    def test_returns_none_when_not_in_repo(self, tmp_path: Path) -> None:
        plain = tmp_path / "plain"
        plain.mkdir()
        assert GitRepo.resolve_for(plain / "x.py") is None

    def test_returns_none_when_git_unavailable(
        self, tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise(*_a: object, **_k: object) -> None:
            raise OSError("git missing")

        monkeypatch.setattr(subprocess, "run", _raise)
        assert GitRepo.resolve_for(tmp_git_repo / "x.py") is None


class TestMainWorktreeRoot:
    def test_main_checkout_answers_itself(self, tmp_git_repo: Path) -> None:
        repo = GitRepo(tmp_git_repo)
        assert repo.main_worktree_root().resolve() == tmp_git_repo.resolve()

    def test_linked_worktree_answers_the_main_checkout(
        self, tmp_git_repo: Path, tmp_path: Path
    ) -> None:
        linked = tmp_path / "linked"
        subprocess.run(
            ["git", "worktree", "add", "-q", "-b", "side", str(linked)],
            cwd=tmp_git_repo,
            capture_output=True,
            check=True,
        )
        resolved = GitRepo.resolve_for(linked)
        assert resolved is not None
        assert resolved.root.resolve() == linked.resolve()
        assert resolved.main_worktree_root().resolve() == tmp_git_repo.resolve()

    def test_unreadable_listing_falls_back_to_root(self, tmp_path: Path) -> None:
        plain = tmp_path / "plain"
        plain.mkdir()
        assert GitRepo(plain).main_worktree_root() == plain


class TestReadConfig:
    def test_absent_key_returns_none(self, tmp_git_repo: Path) -> None:
        repo = GitRepo(tmp_git_repo)
        assert repo.read_config(_KEY) is None

    def test_reads_written_value(self, tmp_git_repo: Path) -> None:
        repo = GitRepo(tmp_git_repo)
        repo.write_config(_KEY, "42")
        assert repo.read_config(_KEY) == "42"

    def test_returns_raw_string_not_parsed(self, tmp_git_repo: Path) -> None:
        """read_config is type-agnostic — returns the raw string; typed parsing
        is the caller's job (e.g. plan_numbering parses int)."""
        repo = GitRepo(tmp_git_repo)
        repo.write_config(_KEY, "not-a-number")
        assert repo.read_config(_KEY) == "not-a-number"

    def test_returns_none_when_git_unavailable(
        self, tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = GitRepo(tmp_git_repo)

        def _raise(*_a: object, **_k: object) -> None:
            raise OSError("git missing")

        monkeypatch.setattr(subprocess, "run", _raise)
        assert repo.read_config(_KEY) is None


class TestRemoteUrls:
    """Every configured remote's URL, whatever the remote is called (Plan 00408 3.8)."""

    def test_no_remotes_is_empty(self, tmp_git_repo: Path) -> None:
        assert GitRepo(tmp_git_repo).remote_urls() == ()

    def test_every_remote_is_listed_not_only_origin(self, tmp_git_repo: Path) -> None:
        run_git(tmp_git_repo, "remote", "add", "origin", "https://example.test/a.git")
        run_git(tmp_git_repo, "remote", "add", "upstream", "https://example.test/b.git")

        assert sorted(GitRepo(tmp_git_repo).remote_urls()) == [
            "https://example.test/a.git",
            "https://example.test/b.git",
        ]

    def test_returns_empty_when_git_unavailable(
        self, tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = GitRepo(tmp_git_repo)

        def _raise(*_a: object, **_k: object) -> None:
            raise OSError("git missing")

        monkeypatch.setattr(subprocess, "run", _raise)
        assert repo.remote_urls() == ()


class TestWriteConfig:
    def test_write_then_read_roundtrips(self, tmp_git_repo: Path) -> None:
        repo = GitRepo(tmp_git_repo)
        repo.write_config(_KEY, "110")
        assert repo.read_config(_KEY) == "110"

    def test_overwrites_previous(self, tmp_git_repo: Path) -> None:
        repo = GitRepo(tmp_git_repo)
        repo.write_config(_KEY, "110")
        repo.write_config(_KEY, "111")
        assert repo.read_config(_KEY) == "111"

    def test_write_raises_on_invalid_repo(self, tmp_path: Path) -> None:
        """FAIL FAST: writing to a non-repo path raises (not a silent no-op)."""
        not_a_repo = tmp_path / "plain"
        not_a_repo.mkdir()
        repo = GitRepo(not_a_repo)
        with pytest.raises(subprocess.CalledProcessError):
            repo.write_config(_KEY, "1")

    def test_value_survives_branch_switch(self, tmp_git_repo: Path) -> None:
        """A --local config value lives in .git/config, so it is identical
        regardless of the checked-out branch (the core stability property)."""
        repo = GitRepo(tmp_git_repo)
        repo.write_config(_KEY, "110")
        subprocess.run(
            ["git", "-C", str(tmp_git_repo), "checkout", "-b", "feature"],
            capture_output=True,
            check=True,
            timeout=git_setup_timeout(),
        )
        assert repo.read_config(_KEY) == "110"


class TestGitRepoValueSemantics:
    def test_equality_by_root(self, tmp_path: Path) -> None:
        """GitRepo is a value object: two instances with the same root are equal."""
        assert GitRepo(tmp_path) == GitRepo(tmp_path)


def _index_identity(repo: Path) -> tuple[int, int]:
    """Inode + mtime of `.git/index` — changes iff git rewrote the index."""
    stat = (repo / ".git" / "index").stat()
    return (stat.st_ino, stat.st_mtime_ns)


def _make_index_stale(repo: Path) -> None:
    """Touch the fixture's tracked file so git WANTS to refresh the index next read.

    Without this the index is already up to date, git skips the refresh anyway,
    and a test asserting "the index was not rewritten" would pass vacuously.
    """
    (repo / "tracked.txt").touch()


class TestReadOnlyGitDoesNotTakeTheIndexLock:
    """Plan 00246: the daemon must not lock the agent's index just to read.

    `git status` is not a read — it refreshes the index and writes it back,
    taking `.git/index.lock`. The daemon does this on every user prompt, every
    status refresh and every daemon start, contending with the agent working in
    the same tree. `GIT_OPTIONAL_LOCKS=0` declines the refresh.

    These tests are behavioural on purpose. Asserting "the env var was passed"
    proves only that we set a variable; asserting the index was not rewritten
    proves the lock was not taken, which is the thing that matters.
    """

    def test_a_read_through_the_runner_does_not_rewrite_the_index(self, tmp_git_repo: Path) -> None:
        _make_index_stale(tmp_git_repo)
        before = _index_identity(tmp_git_repo)

        run_git(tmp_git_repo, "status", "--porcelain")

        assert _index_identity(tmp_git_repo) == before, (
            "a read-only git call rewrote .git/index, which means it took "
            ".git/index.lock and can collide with the agent's own git commands"
        )

    def test_the_control_shows_bare_git_would_have_rewritten_it(self, tmp_git_repo: Path) -> None:
        """Without this, the test above could pass for the wrong reason.

        If git had no interest in refreshing the index here, "not rewritten"
        would be true of any implementation and the test above would be
        vacuous. This pins that the scenario really does provoke a rewrite.
        """
        _make_index_stale(tmp_git_repo)
        before = _index_identity(tmp_git_repo)

        subprocess.run(
            ["git", "-C", str(tmp_git_repo), "status", "--porcelain"],
            capture_output=True,
            check=True,
            timeout=git_setup_timeout(),
        )

        assert _index_identity(tmp_git_repo) != before, (
            "scenario does not provoke an index refresh, so the sibling test "
            "would pass vacuously — fix the fixture, not the assertion"
        )

    def test_output_is_still_returned_verbatim(self, tmp_git_repo: Path) -> None:
        """Declining the refresh must not change what git reports."""
        (tmp_git_repo / "new.txt").write_text("x\n", encoding="utf-8")

        result = run_git(tmp_git_repo, "status", "--porcelain")

        assert result.returncode == 0
        assert "new.txt" in result.stdout

    def test_failure_is_reported_not_raised(self, tmp_path: Path) -> None:
        """Callers branch on returncode; a non-repo is an answer, not a crash."""
        not_a_repo = tmp_path / "bare"
        not_a_repo.mkdir()

        result = run_git(not_a_repo, "rev-parse", "--git-dir")

        assert result.returncode != 0
        assert result.stderr != ""

    def test_the_parent_environment_survives(self, tmp_git_repo: Path) -> None:
        """The runner ADDS a variable; it must not replace the environment.

        A runner that passed only its own variable would drop PATH and git
        would not be found at all — so this is pinned rather than assumed.
        """
        result = run_git(tmp_git_repo, "rev-parse", "--show-toplevel")

        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() != ""

    def test_output_that_is_not_valid_utf8_is_reported_not_raised(self, tmp_git_repo: Path) -> None:
        """The "never raises" contract has to hold for BYTES too (Plan 00248 F2).

        ``text=True`` decodes with ``errors="strict"``, so one invalid byte in
        git's stdout raises ``UnicodeDecodeError`` — which is a ``ValueError``,
        so neither ``OSError`` nor ``SubprocessError`` catches it and it escapes
        this runner entirely.

        That is not a theoretical shape. ``claude_md_injector`` reads a committed
        CLAUDE.md with ``git show`` on the daemon-startup path, whose caller
        (``DaemonController.initialise``) has no try/except and a comment
        asserting this cannot raise. One mis-encoded byte anywhere in that file
        would stop the daemon from starting.
        """
        undecodable = tmp_git_repo / "bad.txt"
        undecodable.write_bytes(b"before \xff\xfe after\n")
        run_git(tmp_git_repo, "add", "bad.txt")
        committed = run_git(
            tmp_git_repo, "commit", "-m", "commit a file git cannot decode as UTF-8"
        )

        # Assert the SETUP worked before asserting the behaviour. Without this the
        # test fails at the `git show` below with "invalid object name 'HEAD'",
        # which describes the fixture rather than the thing under test — the
        # actual CI failure this test shipped with.
        assert committed.returncode == 0, committed.stderr

        result = run_git(tmp_git_repo, "show", "HEAD:./bad.txt")

        assert result.returncode == 0, result.stderr
        assert "before" in result.stdout
        assert "after" in result.stdout

    def test_the_existing_read_helpers_route_through_it(self, tmp_git_repo: Path) -> None:
        """`resolve_for` / `read_config` must stop locking too.

        They are the reads the daemon already funnels through this module, so a
        runner that only new callers use would leave them locking.
        """
        resolved = GitRepo.resolve_for(tmp_git_repo / "src" / "x.py")
        assert resolved is not None

        _make_index_stale(tmp_git_repo)
        before = _index_identity(tmp_git_repo)

        GitRepo.resolve_for(tmp_git_repo / "src" / "x.py")
        resolved.read_config(_KEY)

        assert _index_identity(tmp_git_repo) == before


class TestEveryGitCallIsBounded:
    """A wedged git must never stall a hook dispatch or daemon startup."""

    def test_the_runner_passes_a_timeout(self, tmp_git_repo: Path) -> None:
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(tmp_git_repo, "status", "--porcelain")

        assert runner.call_args.kwargs["timeout"] is not None

    def test_a_caller_may_tighten_the_timeout(self, tmp_git_repo: Path) -> None:
        """Hot paths (status line, per-prompt) want a shorter bound than startup."""
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(tmp_git_repo, "status", timeout=Timeout.GIT_STATUS_SHORT)

        assert runner.call_args.kwargs["timeout"] == Timeout.GIT_STATUS_SHORT

    def test_a_timeout_is_reported_not_raised(self, tmp_git_repo: Path) -> None:
        """A wedged git is a failed read, not a daemon crash."""
        with mock.patch("subprocess.run") as runner:
            runner.side_effect = subprocess.TimeoutExpired(["git"], 1)
            result = run_git(tmp_git_repo, "status")

        assert result.returncode != 0

    def test_a_timeout_is_told_apart_from_an_absent_git(self, tmp_git_repo: Path) -> None:
        """A caller that denies on failure can say 'retry' only for a timeout."""
        with mock.patch("subprocess.run") as runner:
            runner.side_effect = subprocess.TimeoutExpired(["git"], 1)
            timed_out = run_git(tmp_git_repo, "status")
            runner.side_effect = FileNotFoundError("git")
            absent = run_git(tmp_git_repo, "status")

        assert timed_out.returncode == GIT_TIMED_OUT
        assert absent.returncode != GIT_TIMED_OUT
        assert absent.returncode != 0


class TestCallerSuppliedEnvironment:
    """Some callers must ADD a variable — e.g. a fetch that must never prompt."""

    def test_caller_variables_are_added_to_the_environment(self, tmp_git_repo: Path) -> None:
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(tmp_git_repo, "ls-remote", env={"GIT_TERMINAL_PROMPT": "0"})

        passed = runner.call_args.kwargs["env"]
        assert passed["GIT_TERMINAL_PROMPT"] == "0"

    def test_caller_variables_do_not_replace_the_environment(self, tmp_git_repo: Path) -> None:
        """Replacing it would drop PATH, and git would not be found at all."""
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(tmp_git_repo, "ls-remote", env={"GIT_TERMINAL_PROMPT": "0"})

        passed = runner.call_args.kwargs["env"]
        assert "PATH" in passed

    def test_the_declined_index_lock_survives_a_caller_environment(
        self, tmp_git_repo: Path
    ) -> None:
        """The whole point of the runner must not be overridable by accident."""
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(tmp_git_repo, "ls-remote", env={"GIT_TERMINAL_PROMPT": "0"})

        assert runner.call_args.kwargs["env"]["GIT_OPTIONAL_LOCKS"] == "0"

    def test_a_caller_cannot_re_enable_the_optional_lock(self, tmp_git_repo: Path) -> None:
        """Not theoretical: a caller passing a whole `os.environ` copy would
        otherwise reinstate an inherited value and silently undo the runner's
        one guarantee.
        """
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(tmp_git_repo, "status", env={"GIT_OPTIONAL_LOCKS": "1"})

        assert runner.call_args.kwargs["env"]["GIT_OPTIONAL_LOCKS"] == "0", (
            "a caller overrode the declined index lock, so the runner no longer "
            "guarantees the property it exists for"
        )


class TestAnIsolatedEnvironmentDropsEveryInheritedGitVariable:
    """D-EXEC 1 (Plan 00627 Task 3.9): an IsolatedGitEnv replaces the git part of
    the inherited environment instead of laying variables over it."""

    _INHERITED = (
        "GIT_CONFIG_PARAMETERS",
        "GIT_EXEC_PATH",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_NAMESPACE",
    )

    def test_inherited_git_variables_are_dropped(
        self, tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in self._INHERITED:
            monkeypatch.setenv(name, "inherited")
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(tmp_git_repo, "status", env=IsolatedGitEnv({"GIT_TERMINAL_PROMPT": "0"}))

        passed = runner.call_args.kwargs["env"]
        assert not set(self._INHERITED) & set(passed)
        assert passed["GIT_TERMINAL_PROMPT"] == "0"
        assert passed["GIT_OPTIONAL_LOCKS"] == "0"
        assert "PATH" in passed

    def test_a_plain_mapping_still_overlays(
        self, tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'a.b'='c'")
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(tmp_git_repo, "status", env={"GIT_TERMINAL_PROMPT": "0"})

        assert runner.call_args.kwargs["env"]["GIT_CONFIG_PARAMETERS"] == "'a.b'='c'"

    def test_it_survives_a_dict_copy_only_as_a_plain_mapping(self) -> None:
        """A copy loses the marker, so callers pass the object itself through."""
        isolated = IsolatedGitEnv({"A": "1"})
        assert dict(isolated) == {"A": "1"}
        assert len(isolated) == 1


class TestGitReadsTheRealObjects:
    """Replace refs and legacy grafts never reach a daemon git read (Plan 00622 D2).

    Either can make a commit look empty, or make the default look as if it holds a
    branch, so a delete proof reading through one would delete real content.
    """

    def test_replace_refs_are_ignored(self, tmp_git_repo: Path) -> None:
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(tmp_git_repo, "log")

        assert runner.call_args.kwargs["env"]["GIT_NO_REPLACE_OBJECTS"] == "1"

    def test_the_graft_file_points_where_no_file_can_exist(self, tmp_git_repo: Path) -> None:
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(tmp_git_repo, "log")

        graft_file = Path(runner.call_args.kwargs["env"]["GIT_GRAFT_FILE"])
        assert not graft_file.exists()
        assert graft_file.parent.is_file() or graft_file.parent.is_char_device()

    def test_a_caller_cannot_re_enable_replacements_or_grafts(self, tmp_git_repo: Path) -> None:
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(
                tmp_git_repo,
                "log",
                env={"GIT_NO_REPLACE_OBJECTS": "0", "GIT_GRAFT_FILE": "grafts"},
            )

        passed = runner.call_args.kwargs["env"]
        assert passed["GIT_NO_REPLACE_OBJECTS"] == "1"
        assert passed["GIT_GRAFT_FILE"] != "grafts"

    def test_a_real_replace_ref_and_graft_are_not_followed(self, tmp_git_repo: Path) -> None:
        def plain(*args: str) -> str:
            return subprocess.run(
                ["git", "-C", str(tmp_git_repo), *args], check=True, capture_output=True, text=True
            ).stdout.strip()

        (tmp_git_repo / "a.txt").write_text("a\n", encoding="utf-8")
        plain("add", "a.txt")
        plain("commit", "-q", "-m", "a")
        tip = plain("rev-parse", "HEAD")
        parent = plain("rev-parse", "HEAD~1")
        fake = plain(
            "commit-tree", plain("rev-parse", f"{parent}^{{tree}}"), "-p", parent, "-m", "x"
        )
        plain("replace", tip, fake)
        assert (
            plain("rev-parse", "HEAD^{tree}")
            != run_git(tmp_git_repo, "rev-parse", "HEAD^{tree}").stdout.strip()
        )
        assert run_git(tmp_git_repo, "rev-parse", "HEAD^{tree}").stdout.strip() == plain(
            "--no-replace-objects", "rev-parse", "HEAD^{tree}"
        )
        plain("replace", "-d", tip)
        grafts = tmp_git_repo / ".git" / "info" / "grafts"
        grafts.parent.mkdir(parents=True, exist_ok=True)
        grafts.write_text(f"{tip}\n", encoding="utf-8")
        assert run_git(tmp_git_repo, "rev-list", "--parents", "-n1", tip).stdout.split() == [
            tip,
            parent,
        ]


class TestARelocatedRepositoryIsNotInherited:
    """``-C <cwd>`` must name the repository git answers for (Plan 00483 N154).

    ``GIT_DIR``, ``GIT_WORK_TREE``, ``GIT_INDEX_FILE`` and ``GIT_COMMON_DIR``
    each override ``-C``, so one inherited from the daemon's own environment, or
    smuggled in by a caller's whole-``os.environ`` copy, makes every probe answer
    for a different repository with no error.
    """

    @pytest.mark.parametrize("name", sorted(RELOCATING_VARIABLES))
    def test_run_git_drops_an_inherited_relocating_variable(
        self, tmp_git_repo: Path, name: str
    ) -> None:
        with (
            mock.patch.dict("os.environ", {name: "/elsewhere"}),
            mock.patch("subprocess.run") as runner,
        ):
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(tmp_git_repo, "status")

        passed = runner.call_args.kwargs["env"]
        assert name not in passed
        assert passed["GIT_OPTIONAL_LOCKS"] == "0"

    def test_run_git_honours_a_relocating_variable_a_caller_passes(
        self, tmp_git_repo: Path
    ) -> None:
        """A caller that needs another index passes it explicitly (a simulated add)."""
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, "", "")
            run_git(tmp_git_repo, "status", env={"GIT_INDEX_FILE": "/elsewhere/index"})

        assert runner.call_args.kwargs["env"]["GIT_INDEX_FILE"] == "/elsewhere/index"

    def test_a_caller_scratch_index_leaves_the_real_index_untouched(
        self, tmp_git_repo: Path, tmp_path_factory: pytest.TempPathFactory
    ) -> None:
        scratch = tmp_path_factory.mktemp("scratch_index") / "index"
        (tmp_git_repo / "new.txt").write_text("x\n")
        real_index = tmp_git_repo / ".git" / "index"
        before = real_index.read_bytes()

        result = run_git(tmp_git_repo, "add", "new.txt", env={"GIT_INDEX_FILE": str(scratch)})

        assert result.returncode == 0
        assert scratch.exists()
        assert real_index.read_bytes() == before

    def test_read_blobs_drops_an_inherited_relocating_variable(self, tmp_git_repo: Path) -> None:
        with (
            mock.patch.dict("os.environ", {"GIT_DIR": "/elsewhere/.git"}),
            mock.patch("subprocess.run") as runner,
        ):
            runner.return_value = subprocess.CompletedProcess([], 0, b"", b"")
            read_blobs(tmp_git_repo, ["0" * 40])

        passed = runner.call_args.kwargs["env"]
        assert "GIT_DIR" not in passed
        assert passed["GIT_OPTIONAL_LOCKS"] == "0"

    def test_a_real_probe_answers_for_the_directory_it_was_given(
        self, tmp_git_repo: Path, tmp_path_factory: pytest.TempPathFactory
    ) -> None:
        other = tmp_path_factory.mktemp("other_repo")
        _git_init(other)
        inherited = {"GIT_DIR": str(other / ".git")}

        with mock.patch.dict("os.environ", inherited):
            answer = run_git(tmp_git_repo, "rev-parse", "--absolute-git-dir").stdout.strip()

        assert Path(answer).resolve() == (tmp_git_repo / ".git").resolve()

    def test_the_control_shows_bare_git_would_have_been_relocated(
        self, tmp_git_repo: Path, tmp_path_factory: pytest.TempPathFactory
    ) -> None:
        other = tmp_path_factory.mktemp("other_repo")
        _git_init(other)
        env = {**os.environ, "GIT_DIR": str(other / ".git")}

        bare = subprocess.run(
            ["git", "-C", str(tmp_git_repo), "rev-parse", "--git-dir"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=git_setup_timeout(),
        )

        assert Path(bare.stdout.strip()).resolve() == (other / ".git").resolve()


class TestIsLinkedWorktree:
    """``is_linked_worktree`` tells a ``git worktree add`` checkout from the main one.

    The daemon regenerates CLAUDE.md on every restart and auto-commits it; in
    a linked worktree that commit lands on the worktree's branch, and the main
    checkout's own regeneration lands on main, so the two blocks conflict on
    every merge back. Both the injector and the status line need the same
    filesystem probe, so it lives here.
    """

    def test_main_checkout_is_not_a_linked_worktree(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.utils.git_repo import is_linked_worktree

        _git_init(tmp_path)
        assert is_linked_worktree(tmp_path) is False

    def test_a_git_worktree_add_checkout_is(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.utils.git_repo import is_linked_worktree

        main = tmp_path / "main"
        main.mkdir()
        _git_init(main)
        (main / "seed.txt").write_text("seed\n")
        subprocess.run(["git", "add", "seed.txt"], cwd=main, capture_output=True, check=True)
        subprocess.run(["git", "commit", "-m", "seed"], cwd=main, capture_output=True, check=True)
        linked = tmp_path / "linked"
        subprocess.run(
            ["git", "worktree", "add", str(linked), "-b", "worktree-x"],
            cwd=main,
            capture_output=True,
            check=True,
        )

        assert is_linked_worktree(linked) is True
        assert is_linked_worktree(main) is False

    def test_not_a_repo_at_all_is_not(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.utils.git_repo import is_linked_worktree

        assert is_linked_worktree(tmp_path) is False


class TestGitVisiblePaths:
    """``git_visible_paths`` (Plan 00466 N9): the single shared "what counts
    as part of the project" answer every filesystem-walking QA corpus should
    consult -- tracked files, plus untracked files no ``.gitignore`` rule
    excludes."""

    def test_tracked_file_is_visible(self, tmp_git_repo: Path) -> None:
        visible = git_visible_paths(tmp_git_repo)
        assert visible is not None
        assert "tracked.txt" in visible

    def test_untracked_not_ignored_file_is_visible(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / "new.txt").write_text("new\n", encoding="utf-8")
        visible = git_visible_paths(tmp_git_repo)
        assert visible is not None
        assert "new.txt" in visible

    def test_gitignored_file_is_not_visible(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
        (tmp_git_repo / "ignored.txt").write_text("x\n", encoding="utf-8")
        visible = git_visible_paths(tmp_git_repo)
        assert visible is not None
        assert "ignored.txt" not in visible

    def test_gitignored_directory_contents_are_not_visible(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / ".gitignore").write_text("vendored/\n", encoding="utf-8")
        (tmp_git_repo / "vendored" / "sub").mkdir(parents=True)
        (tmp_git_repo / "vendored" / "sub" / "SPEC.md").write_text("x\n", encoding="utf-8")
        visible = git_visible_paths(tmp_git_repo)
        assert visible is not None
        assert "vendored/sub/SPEC.md" not in visible

    def test_not_a_git_repo_returns_none(self, tmp_path: Path) -> None:
        plain = tmp_path / "plain"
        plain.mkdir()
        assert git_visible_paths(plain) is None

    def test_untracked_protected_pattern_file_is_excluded(self, tmp_git_repo: Path) -> None:
        """Plan 00412: git counts an untracked, non-ignored protected-looking
        file as visible content -- this is the filter every downstream
        content-reading corpus (docs_qa, comment_finder, format-markdown,
        doc_truth) relies on to never see it.

        The filename is built from ``DEFAULT_PROTECTED_PATTERNS`` at
        runtime, not spelled out here, so this module's own source never
        carries a protected-looking token itself.
        """
        from claude_code_hooks_daemon.utils import secret_file_matching as sfm

        both_edges_pattern = next(p for p in sfm.DEFAULT_PROTECTED_PATTERNS if p.count("*") == 2)
        protected_name = both_edges_pattern.replace("*", "x")
        (tmp_git_repo / protected_name).write_text("x\n", encoding="utf-8")

        visible = git_visible_paths(tmp_git_repo)

        assert visible is not None
        assert protected_name not in visible
        assert "tracked.txt" in visible

    def test_tracked_protected_pattern_file_is_also_excluded(self, tmp_git_repo: Path) -> None:
        """Not just untracked -- a COMMITTED protected-looking file is
        excluded too; git tracking it is not the same as it being safe to
        read. The exact-match (no-wildcard) pattern is used AS the filename,
        again taken from ``DEFAULT_PROTECTED_PATTERNS`` at runtime rather
        than spelled out here (see the sibling test above)."""
        from claude_code_hooks_daemon.utils import secret_file_matching as sfm

        exact_pattern = next(p for p in sfm.DEFAULT_PROTECTED_PATTERNS if "*" not in p)
        target = tmp_git_repo / exact_pattern
        target.write_text("not a real key\n", encoding="utf-8")
        subprocess.run(
            ["git", "add", exact_pattern], cwd=tmp_git_repo, capture_output=True, check=True
        )
        subprocess.run(
            ["git", "commit", "-m", "add fixture"],
            cwd=tmp_git_repo,
            capture_output=True,
            check=True,
        )

        visible = git_visible_paths(tmp_git_repo)

        assert visible is not None
        assert exact_pattern not in visible

    def test_a_project_configured_protected_pattern_is_also_honoured(
        self, tmp_git_repo: Path
    ) -> None:
        """The filter consults the LIVE ``secret_file_guard`` config, not
        just the shipped defaults -- proven with a pattern the shipped
        defaults do not themselves carry. Mirrors
        ``TestResolveConfiguredPatterns.test_reads_a_real_config_with_mode_replace_and_custom_patterns``
        in ``test_secret_file_matching.py``; the real gitignored secret word
        list is never touched."""
        from unittest.mock import patch

        from claude_code_hooks_daemon.core.project_context import ProjectContext
        from claude_code_hooks_daemon.utils import secret_file_matching as sfm

        config_path = tmp_git_repo / "hooks-daemon.yaml"
        config_path.write_text(
            "version: '2.0'\n"
            "handlers:\n"
            "  pre_tool_use:\n"
            "    secret_file_guard:\n"
            "      options:\n"
            "        mode: replace\n"
            "        protected_paths:\n"
            "          - '*.my-custom-fixture-shape'\n",
            encoding="utf-8",
        )
        (tmp_git_repo / "app.my-custom-fixture-shape").write_text("x\n", encoding="utf-8")
        sfm.reset_configured_patterns_cache()
        try:
            with (
                patch.object(ProjectContext, "is_initialized", return_value=True),
                patch.object(ProjectContext, "config_path", return_value=config_path),
            ):
                visible = git_visible_paths(tmp_git_repo)
        finally:
            sfm.reset_configured_patterns_cache()
        assert visible is not None
        assert "app.my-custom-fixture-shape" not in visible
        assert "tracked.txt" in visible

    def test_git_unavailable_returns_none(
        self, tmp_git_repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise(*_a: object, **_k: object) -> None:
            raise OSError("git missing")

        monkeypatch.setattr(subprocess, "run", _raise)
        assert git_visible_paths(tmp_git_repo) is None

    def test_a_submodule_style_gitdir_file_is_not(self, tmp_path: Path) -> None:
        """A submodule's ``.git`` is also a file, pointing at ``modules/`` not ``worktrees/``."""
        from claude_code_hooks_daemon.utils.git_repo import is_linked_worktree

        (tmp_path / ".git").write_text("gitdir: ../.git/modules/sub\n")
        assert is_linked_worktree(tmp_path) is False


class TestReadBlobs:
    """``read_blobs``: many blobs from ONE ``git cat-file --batch`` (ledger 00474 N244)."""

    def _blob(self, repo: Path, name: str, content: bytes) -> str:
        (repo / name).write_bytes(content)
        result = subprocess.run(
            ["git", "-C", str(repo), "hash-object", "-w", name],
            capture_output=True,
            check=True,
            text=True,
            timeout=git_setup_timeout(),
        )
        return result.stdout.strip()

    def test_reads_each_blob_by_sha(self, tmp_git_repo: Path) -> None:
        first = self._blob(tmp_git_repo, "a", b"one\n")
        second = self._blob(tmp_git_repo, "b", b"two\ntwo\n")

        assert read_blobs(tmp_git_repo, [first, second]) == {
            first: b"one\n",
            second: b"two\ntwo\n",
        }

    def test_binary_content_does_not_shift_later_blobs(self, tmp_git_repo: Path) -> None:
        odd = self._blob(tmp_git_repo, "odd", b"\xff\xfe\n\n")
        after = self._blob(tmp_git_repo, "after", b"after")

        blobs = read_blobs(tmp_git_repo, [odd, after])

        assert blobs == {odd: b"\xff\xfe\n\n", after: b"after"}

    def test_an_unknown_sha_is_left_out(self, tmp_git_repo: Path) -> None:
        known = self._blob(tmp_git_repo, "a", b"x")

        assert read_blobs(tmp_git_repo, ["0" * 40, known]) == {known: b"x"}

    def test_a_blob_only_in_the_callers_scratch_object_store_is_read(
        self, tmp_git_repo: Path, tmp_path: Path
    ) -> None:
        scratch = tmp_path / "scratch-objects"
        scratch.mkdir()
        scratch_env = {
            "GIT_OBJECT_DIRECTORY": str(scratch),
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(tmp_git_repo / ".git" / "objects"),
        }
        (tmp_git_repo / "only-scratch").write_bytes(b"scratch only\n")
        written = subprocess.run(
            ["git", "-C", str(tmp_git_repo), "hash-object", "-w", "only-scratch"],
            capture_output=True,
            check=True,
            text=True,
            timeout=git_setup_timeout(),
            env={**os.environ, **scratch_env},
        )
        sha = written.stdout.strip()

        assert read_blobs(tmp_git_repo, [sha]) == {}
        assert read_blobs(tmp_git_repo, [sha], env=scratch_env) == {sha: b"scratch only\n"}

    def test_the_callers_index_file_reaches_git(self, tmp_git_repo: Path) -> None:
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess([], 0, b"", b"")
            read_blobs(tmp_git_repo, ["a" * 40], env={"GIT_INDEX_FILE": "/scratch/index"})

        passed = runner.call_args.kwargs["env"]
        assert passed["GIT_INDEX_FILE"] == "/scratch/index"
        assert passed["GIT_OPTIONAL_LOCKS"] == "0"

    def test_no_shas_spawns_nothing(self, tmp_path: Path) -> None:
        with mock.patch("subprocess.run") as spawn:
            assert read_blobs(tmp_path, []) == {}
        spawn.assert_not_called()

    def test_git_that_cannot_run_is_unavailable(self, tmp_path: Path) -> None:
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("no git")):
            assert read_blobs(tmp_path, ["a" * 40]) is None

    def test_a_failing_git_is_unavailable(self, tmp_path: Path) -> None:
        assert read_blobs(tmp_path, ["a" * 40]) is None

    @pytest.mark.parametrize(
        "reply", [b"no newline", b"abc blob\n", b"abc blob x\n", b"abc blob 9\nshort"]
    )
    def test_a_reply_that_does_not_parse_is_unavailable(self, tmp_path: Path, reply: bytes) -> None:
        done = subprocess.CompletedProcess([], 0, reply, b"")
        with mock.patch("subprocess.run", return_value=done):
            assert read_blobs(tmp_path, ["a" * 40]) is None


class TestIsWorktreeOfRepo:
    """``is_worktree_of_repo``: a linked worktree that belongs to THIS repository."""

    @staticmethod
    def _main_repo(path: Path) -> Path:
        (path / ".git" / "worktrees").mkdir(parents=True)
        return path

    @staticmethod
    def _worktree(path: Path, gitdir: str) -> Path:
        path.mkdir(parents=True)
        (path / ".git").write_text(f"gitdir: {gitdir}\n")
        return path

    def test_worktree_of_the_same_repository(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.utils.git_repo import is_worktree_of_repo

        project = self._main_repo(tmp_path / "project")
        worktree = self._worktree(project / "untracked" / "wt", f"{project}/.git/worktrees/wt")
        assert is_worktree_of_repo(worktree, project) is True

    def test_relative_gitdir_is_resolved_against_the_checkout(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.utils.git_repo import is_worktree_of_repo

        project = self._main_repo(tmp_path / "project")
        worktree = self._worktree(project / "wt", "../.git/worktrees/wt")
        assert is_worktree_of_repo(worktree, project) is True

    def test_worktree_of_a_different_repository(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.utils.git_repo import is_worktree_of_repo

        project = self._main_repo(tmp_path / "project")
        other = self._main_repo(tmp_path / "other")
        worktree = self._worktree(project / "wt", f"{other}/.git/worktrees/wt")
        assert is_worktree_of_repo(worktree, project) is False

    def test_project_that_is_itself_a_linked_worktree(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.utils.git_repo import is_worktree_of_repo

        main = self._main_repo(tmp_path / "main")
        project = self._worktree(tmp_path / "project", f"{main}/.git/worktrees/project")
        sibling = self._worktree(project / "wt", f"{main}/.git/worktrees/wt")
        assert is_worktree_of_repo(sibling, project) is True

    def test_plain_clone_is_not_a_worktree(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.utils.git_repo import is_worktree_of_repo

        project = self._main_repo(tmp_path / "project")
        clone = self._main_repo(project / "vendor" / "clone")
        assert is_worktree_of_repo(clone, project) is False

    def test_submodule_is_not_a_worktree(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.utils.git_repo import is_worktree_of_repo

        project = self._main_repo(tmp_path / "project")
        sub = self._worktree(project / "sub", f"{project}/.git/modules/sub")
        assert is_worktree_of_repo(sub, project) is False

    def test_unreadable_project_git_entry_is_not_a_match(self, tmp_path: Path) -> None:
        from claude_code_hooks_daemon.utils.git_repo import is_worktree_of_repo

        project = tmp_path / "project"
        project.mkdir()
        worktree = self._worktree(project / "wt", f"{project}/.git/worktrees/wt")
        assert is_worktree_of_repo(worktree, project) is False


class TestGitCommandErrors:
    """``GIT_COMMAND_ERRORS`` is the one tuple callers catch around a git run."""

    @pytest.mark.parametrize(
        "error",
        [
            subprocess.CalledProcessError(1, ["git"]),
            subprocess.TimeoutExpired(["git"], 1),
            OSError("git missing"),
        ],
    )
    def test_catches_every_git_launch_failure(self, error: BaseException) -> None:
        from claude_code_hooks_daemon.utils.git_repo import GIT_COMMAND_ERRORS

        caught = False
        try:
            raise error
        except GIT_COMMAND_ERRORS:
            caught = True
        assert caught


class TestRunGitRecords:
    """The streamed listing: records arrive one by one and failures are statuses."""

    def test_delivers_every_record(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / "b.txt").write_text("x\n")
        seen: list[bytes] = []
        status = run_git_records(tmp_git_repo, "ls-files", "-z", "--others", on_record=seen.append)
        assert status == 0
        assert seen == [b"b.txt"]

    def test_a_record_split_across_chunks_arrives_whole(self, tmp_git_repo: Path) -> None:
        for name in ("one.txt", "two.txt", "three.txt"):
            (tmp_git_repo / name).write_text("x\n")
        seen: list[bytes] = []
        with mock.patch("claude_code_hooks_daemon.utils.git_repo._STREAM_CHUNK_BYTES", 3):
            status = run_git_records(
                tmp_git_repo, "ls-files", "-z", "--others", on_record=seen.append
            )
        assert status == 0
        assert sorted(seen) == [b"one.txt", b"three.txt", b"two.txt"]

    def test_a_failing_git_reports_its_status(self, tmp_path: Path) -> None:
        status = run_git_records(tmp_path, "ls-files", "-z", on_record=lambda record: None)
        assert status != 0

    def test_a_missing_git_is_a_status_not_an_exception(self, tmp_git_repo: Path) -> None:
        with mock.patch("subprocess.Popen", side_effect=OSError("no git")):
            status = run_git_records(tmp_git_repo, "ls-files", on_record=lambda record: None)
        assert status == 127

    def test_a_listing_that_outruns_the_timeout_is_killed(self, tmp_git_repo: Path) -> None:
        started = time.monotonic()
        status = run_git_records(
            tmp_git_repo,
            "-c",
            "alias.slow=!sleep 10",
            "slow",
            on_record=lambda record: None,
            timeout=_SHORT_TIMEOUT,
        )
        elapsed = time.monotonic() - started
        assert status == GIT_TIMED_OUT
        # The alias's ``sleep`` is a grandchild holding git's stdout: killing git
        # alone would leave this call blocked on it until the sleep ended.
        assert elapsed < scaled_seconds(5)

    def test_a_set_cancel_event_stops_git_promptly(self, tmp_git_repo: Path) -> None:
        cancel = threading.Event()
        trigger = threading.Timer(0.2, cancel.set)
        trigger.start()
        started = time.monotonic()
        try:
            status = run_git_records(
                tmp_git_repo,
                "-c",
                "alias.slow=!sleep 10",
                "slow",
                on_record=lambda record: None,
                timeout=git_setup_timeout(),
                cancel=cancel,
            )
        finally:
            trigger.cancel()
        assert time.monotonic() - started < scaled_seconds(5)
        assert status == GIT_CANCELLED

    def test_an_exhausted_deadline_spawns_nothing(self, tmp_git_repo: Path) -> None:
        with mock.patch("subprocess.Popen") as popen:
            with git_deadline(0.0, clock=lambda: 1.0):
                status = run_git_records(tmp_git_repo, "ls-files", on_record=lambda record: None)
        assert status == GIT_TIMED_OUT
        popen.assert_not_called()


class TestRunSshConfig:
    """``ssh -G`` runs through the same spawn and failure handling as git."""

    def test_the_argv_runs_unchanged_with_the_timeout_and_no_shell(self) -> None:
        argv = ["ssh", "-G", "--", "work"]
        with mock.patch("subprocess.run") as runner:
            runner.return_value = subprocess.CompletedProcess(argv, 0, "hostname x\n", "")
            result = run_ssh_config(argv, timeout=git_setup_timeout())
        assert result.stdout == "hostname x\n"
        (called,), options = runner.call_args
        assert called == argv
        assert options["timeout"] == git_setup_timeout()
        assert not options.get("shell", False)

    def test_a_timeout_is_reported_not_raised(self) -> None:
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["ssh"], 5)):
            result = run_ssh_config(["ssh", "-G", "work"], timeout=git_setup_timeout())
        assert result.returncode == GIT_TIMED_OUT

    def test_a_missing_binary_is_reported_with_its_error_type(self) -> None:
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("ssh")):
            result = run_ssh_config(["ssh", "-G", "work"], timeout=git_setup_timeout())
        assert result.returncode == PROCESS_UNAVAILABLE
        assert result.stderr.startswith("FileNotFoundError")

    @pytest.mark.parametrize("argv", [["git", "-G", "x"], ["ssh", "work"], []])
    def test_anything_but_an_ssh_config_read_is_refused(self, argv: list[str]) -> None:
        with mock.patch("subprocess.run") as runner, pytest.raises(ValueError):
            run_ssh_config(argv, timeout=git_setup_timeout())
        runner.assert_not_called()
