"""Tests for WorktreeCreateHandler (Plan 00188).

The handler owns Claude Code's WorktreeCreate hook: it creates a git worktree at
a human-friendly semantic path and returns that absolute path. Claude Code parses
the hook's stdout as the created path, so the response must be the real path (a
directory that exists) and must NEVER be an empty ``{}`` (the original bug, which
Claude Code took literally as ``/<cwd>/{}``).

Tests run against a real temporary git repo — faithful to the production path.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.event import EventType
from claude_code_hooks_daemon.core.hook_result import Decision, HookResult
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.worktree_seed import (
    SEED_MODE_COPY,
    SEED_MODE_SYMLINK,
    SeedEntry,
)
from claude_code_hooks_daemon.core.worktree_side import (
    PruneOutcome,
    WorktreeSide,
    classify_worktrees,
)
from claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler import (
    WorktreeCreateHandler,
)
from claude_code_hooks_daemon.utils.worktree_seeding import (
    WorktreeSeedError,
    seed_link_audit_path,
)


def _refused(result: HookResult) -> str:
    """The reason of a refusal: a deny result that carries no worktree path."""
    assert result.decision == Decision.DENY
    assert result.worktree_path is None
    assert result.reason
    return result.reason


def _branch_names(repo: Path) -> list[str]:
    """Every local branch of ``repo``, sorted."""
    listing = subprocess.run(
        ["git", "-C", str(repo), "branch", "--format=%(refname:short)"],
        capture_output=True,
        text=True,
        check=True,
    )
    return sorted(listing.stdout.split())


def _init_repo(root: Path) -> None:
    """Create a git repo with one commit so worktrees can branch from HEAD.

    It is on ``main`` (the default branch the committed seed baseline is read
    from) and carries a daemon config, as an installed project does: the shared
    seed check reads the main checkout's config and refuses when it cannot.
    """
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "t@t.t"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "t"], check=True)
    (root / "README.md").write_text("hi\n", encoding="utf-8")
    (root / ".claude").mkdir()
    (root / ".claude" / "hooks-daemon.yaml").write_text("version: '2.0'\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "init"], check=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    _init_repo(root)
    return root


@pytest.fixture
def guard_config(tmp_path: Path) -> Iterator[Path]:
    """A readable daemon config, so a copy-mode seed can be judged (Plan 00613).

    Without one the protected set cannot be read and every copy entry is
    refused, which is the behaviour ``TestProtectedCopyOnCreate`` pins.
    """
    config_dir = tmp_path / "daemon-config" / ".claude"
    config_dir.mkdir(parents=True)
    config_path = config_dir / "hooks-daemon.yaml"
    config_path.write_text("version: '2.0'\n", encoding="utf-8")
    with (
        patch.object(ProjectContext, "is_initialized", return_value=True),
        patch.object(ProjectContext, "config_path", return_value=config_path),
    ):
        yield config_path


class TestInitialisation:
    def test_registers_for_worktree_create_event(self) -> None:
        handler = WorktreeCreateHandler()
        assert handler.config_key == "worktree_create"

    def test_matches_all_worktree_create_events(self) -> None:
        handler = WorktreeCreateHandler()
        assert handler.matches({"hook_event_name": EventType.WORKTREE_CREATE.value}) is True


class TestBranchCap:
    """Plan 00558 Task 4.2: a new worktree's branch is held to branches.wip.cap."""

    def _input(self, repo: Path) -> dict:
        return {"cwd": str(repo), "name": "new work", "prompt_id": "p", "session_id": "s"}

    def _handler(self, cap: int) -> WorktreeCreateHandler:
        from claude_code_hooks_daemon.config.models import BranchesConfig, BranchWipConfig

        handler = WorktreeCreateHandler()
        handler._branches = BranchesConfig(
            wip=BranchWipConfig(cap=cap, mode="block", creation_grace=0)
        )
        return handler

    def _open(self, repo: Path, *names: str) -> None:
        for name in names:
            tree = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "HEAD^{tree}"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            sha = subprocess.run(
                ["git", "-C", str(repo), "commit-tree", tree, "-p", "HEAD", "-m", name],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            subprocess.run(
                ["git", "-C", str(repo), "update-ref", f"refs/heads/{name}", sha], check=True
            )

    def test_at_cap_refuses_and_creates_nothing(self, repo: Path) -> None:
        self._open(repo, "one", "two")
        reason = _refused(self._handler(cap=2).handle(self._input(repo)))
        assert "R-BRANCH-WIP-CAP" in reason
        assert "one" in reason and "two" in reason
        assert not (repo / ".claude" / "worktrees").exists() or not any(
            (repo / ".claude" / "worktrees").iterdir()
        )

    def test_cap_refusal_has_one_headline_and_the_caps_own_rule_id(self, repo: Path) -> None:
        from claude_code_hooks_daemon.constants.rule_ids import RuleID

        self._open(repo, "one", "two")
        result = self._handler(cap=2).handle(self._input(repo))
        assert result.reason is not None
        assert result.reason.count("BLOCKED [") == 1
        assert f"explain-rule {RuleID.BRANCH_WIP_CAP}" in result.reason
        assert result.rule == RuleID.BRANCH_WIP_CAP

    def test_dormancy_refusal_is_filed_under_the_dormancy_rule(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.constants.rule_ids import RuleID
        from claude_code_hooks_daemon.core.branch_creation import CreationVerdict
        from claude_code_hooks_daemon.handlers.worktree_create import worktree_create_handler

        def dormant_verdict(*_args: object, **_kwargs: object) -> CreationVerdict:
            return CreationVerdict("deny", ("old-work is dormant",), RuleID.BRANCH_DORMANT)

        monkeypatch.setattr(worktree_create_handler, "creation_verdict", dormant_verdict)
        result = self._handler(cap=5).handle(self._input(repo))
        assert result.reason is not None
        assert result.reason.count("BLOCKED [") == 1
        assert RuleID.BRANCH_DORMANT in result.reason
        assert RuleID.BRANCH_WIP_CAP not in result.reason
        assert result.rule == RuleID.BRANCH_DORMANT

    def test_the_rules_fix_does_not_point_at_a_reason_below_it(self) -> None:
        (rule,) = WorktreeCreateHandler().get_rules()
        assert "below" not in rule.fix

    def test_dormancy_refusal_carries_the_dormancy_rule_id(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from claude_code_hooks_daemon.constants.rule_ids import RuleID
        from claude_code_hooks_daemon.core.branch_creation import CreationVerdict
        from claude_code_hooks_daemon.handlers.worktree_create import worktree_create_handler

        def dormant_verdict(*_args: object, **_kwargs: object) -> CreationVerdict:
            return CreationVerdict("deny", ("old-work is dormant",), RuleID.BRANCH_DORMANT)

        monkeypatch.setattr(worktree_create_handler, "creation_verdict", dormant_verdict)
        reason = _refused(self._handler(cap=5).handle(self._input(repo)))
        assert RuleID.BRANCH_DORMANT in reason
        assert RuleID.BRANCH_WIP_CAP not in reason

    def test_under_cap_creates(self, repo: Path) -> None:
        self._open(repo, "one")
        result = self._handler(cap=3).handle(self._input(repo))
        assert result.worktree_path is not None
        assert Path(result.worktree_path).is_dir()

    def test_existing_worktree_is_reused_without_judging(self, repo: Path) -> None:
        first = self._handler(cap=5).handle(self._input(repo))
        self._open(repo, "one", "two", "three", "four", "five")
        again = self._handler(cap=2).handle(self._input(repo))
        assert again.worktree_path == first.worktree_path


class TestHandle:
    def _input(self, repo: Path, name: str = "Refactor Auth") -> dict:
        return {
            "hook_event_name": EventType.WORKTREE_CREATE.value,
            "cwd": str(repo),
            "name": name,
            "prompt_id": "pid-123",
            "session_id": "sid-456",
        }

    def test_creates_worktree_directory(self, repo: Path) -> None:
        handler = WorktreeCreateHandler()
        result = handler.handle(self._input(repo))
        assert result.worktree_path is not None
        assert Path(result.worktree_path).is_dir()

    def test_records_the_creator_with_the_worktree_create_route(self, repo: Path) -> None:
        result = WorktreeCreateHandler().handle(self._input(repo))
        branch = Path(result.worktree_path or "").name

        def get(key: str) -> str:
            return subprocess.run(
                ["git", "-C", str(repo), "config", "--get", f"branch.{branch}.{key}"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()

        assert get("hooksDaemonRoute") == "worktree_create"
        assert get("hooksDaemonCreator") == "sid-456:"
        assert get("hooksDaemonCreated").isdigit()

    def test_writes_the_origin_marker_so_a_gone_worktree_is_truly_gone(self, repo: Path) -> None:
        # Plan 00646 Task 1.2: the marker is this side's proof it made the
        # worktree, so a prune from here may drop the record once it is gone.
        result = WorktreeCreateHandler().handle(self._input(repo))
        path = Path(result.worktree_path or "")
        shutil.rmtree(path)
        sides = {c.record.path.name: c.side for c in classify_worktrees(repo)}
        assert sides[path.name] is WorktreeSide.TRULY_GONE

    def test_a_failed_marker_write_still_answers_and_the_record_is_spared(self, repo: Path) -> None:
        with patch(
            "claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler.mark_origin",
            side_effect=PermissionError("read-only admin dir"),
        ):
            result = WorktreeCreateHandler().handle(self._input(repo))
        path = Path(result.worktree_path or "")
        assert path.is_dir()
        shutil.rmtree(path)
        sides = {c.record.path.name: c.side for c in classify_worktrees(repo)}
        assert sides[path.name] is WorktreeSide.UNVERIFIABLE

    def test_the_undo_prune_fits_the_one_cleanup_slot(self, repo: Path) -> None:
        # Review finding: the sparing prune gets the slot the bare prune had.
        seen: list[tuple[float, float]] = []

        def fake(cwd: Path, *, timeout: float, deadline: float) -> PruneOutcome:
            seen.append((timeout, deadline - time.monotonic()))
            return PruneOutcome(pruned=True)

        with patch(
            "claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler"
            ".prune_sparing_other_side",
            side_effect=fake,
        ):
            WorktreeCreateHandler._prune(str(repo))
        slot = Timeout.GIT_WORKTREE_CLEANUP_MAX
        assert len(seen) == 1
        timeout, window = seen[0]
        assert timeout <= slot
        assert window <= timeout

    def test_path_is_semantic_and_absolute(self, repo: Path) -> None:
        handler = WorktreeCreateHandler()
        result = handler.handle(self._input(repo))
        path = Path(result.worktree_path or "")
        assert path.is_absolute()
        assert path.name.startswith("refactor-auth-")
        assert str(path).startswith(f"{repo}/.claude/worktrees/")

    def test_registers_a_real_git_worktree(self, repo: Path) -> None:
        handler = WorktreeCreateHandler()
        result = handler.handle(self._input(repo))
        listing = subprocess.run(
            ["git", "-C", str(repo), "worktree", "list"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        assert result.worktree_path is not None
        assert result.worktree_path in listing

    def test_response_json_is_worktree_path_not_braces(self, repo: Path) -> None:
        handler = WorktreeCreateHandler()
        result = handler.handle(self._input(repo))
        payload = result.to_json(EventType.WORKTREE_CREATE.value)
        # This repo has no remote, so the seed warning rides along as systemMessage.
        assert payload["worktreePath"] == result.worktree_path
        assert set(payload) <= {"worktreePath", "systemMessage"}
        assert payload != {}
        assert "{}" not in str(payload["worktreePath"])

    def test_idempotent_on_refire(self, repo: Path) -> None:
        handler = WorktreeCreateHandler()
        first = handler.handle(self._input(repo))
        second = handler.handle(self._input(repo))
        assert first.worktree_path == second.worktree_path
        assert Path(second.worktree_path or "").is_dir()

    def test_returns_hook_result(self, repo: Path) -> None:
        handler = WorktreeCreateHandler()
        assert isinstance(handler.handle(self._input(repo)), HookResult)

    def test_unnamed_agent_falls_back_to_worktree_slug(self, repo: Path) -> None:
        handler = WorktreeCreateHandler()
        payload = self._input(repo, name="")
        result = handler.handle(payload)
        assert Path(result.worktree_path or "").name.startswith("worktree-")


class TestRepoRootResolution:
    """Plan 00267 Phase 1: anchor the worktree to the REPO ROOT, not to cwd.

    The handler took ``hook_input["cwd"]`` verbatim and never asked git where
    the repository root was. A session whose cwd is a subdirectory therefore
    got its worktrees under that subdirectory — ``<subdir>/.claude/worktrees/``
    — scattering them anywhere a session happened to be standing instead of
    collecting them at one predictable place per repo.

    Resolution failure deliberately falls back to the raw cwd: that is exactly
    today's behaviour, so a repo where the root cannot be resolved is no worse
    off than before, and only the resolvable case changes.
    """

    def _input(self, cwd: Path, name: str = "Refactor Auth") -> dict:
        return {
            "hook_event_name": EventType.WORKTREE_CREATE.value,
            "cwd": str(cwd),
            "name": name,
            "prompt_id": "pid-123",
            "session_id": "sid-456",
        }

    def test_subdirectory_cwd_anchors_worktree_at_repo_root(self, repo: Path) -> None:
        subdir = repo / "src" / "deep"
        subdir.mkdir(parents=True)

        handler = WorktreeCreateHandler()
        result = handler.handle(self._input(subdir))

        path = Path(result.worktree_path or "")
        assert str(path).startswith(f"{repo}/.claude/worktrees/")
        assert "deep" not in str(path.parent), f"worktree nested under the cwd: {path}"

    def test_subdirectory_cwd_registers_the_worktree_with_the_repo(self, repo: Path) -> None:
        subdir = repo / "src"
        subdir.mkdir()

        handler = WorktreeCreateHandler()
        result = handler.handle(self._input(subdir))

        listing = subprocess.run(
            ["git", "-C", str(repo), "worktree", "list"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        assert result.worktree_path is not None
        assert result.worktree_path in listing

    def test_repo_root_cwd_is_unchanged(self, repo: Path) -> None:
        """Regression guard: the already-correct case must not move."""
        handler = WorktreeCreateHandler()
        result = handler.handle(self._input(repo))
        assert str(Path(result.worktree_path or "")).startswith(f"{repo}/.claude/worktrees/")

    def test_two_subdirectories_share_one_worktrees_directory(self, repo: Path) -> None:
        """The point of anchoring: placement stops depending on where you stood."""
        first = repo / "src"
        second = repo / "docs" / "guides"
        first.mkdir()
        second.mkdir(parents=True)

        handler = WorktreeCreateHandler()
        a = handler.handle(self._input(first, name="alpha"))
        b = handler.handle(self._input(second, name="beta"))

        assert Path(a.worktree_path or "").parent == Path(b.worktree_path or "").parent

    def test_non_repo_cwd_still_fails_loudly(self, tmp_path: Path) -> None:
        """Unresolvable root falls back to cwd, so git still refuses — loudly."""
        outside = tmp_path / "not-a-repo"
        outside.mkdir()

        handler = WorktreeCreateHandler()
        with pytest.raises(subprocess.CalledProcessError):
            handler.handle(self._input(outside))


class TestLinkedWorktreeCwd:
    """N563: a session standing inside a LINKED worktree anchors to the MAIN checkout.

    ``git rev-parse --show-toplevel`` inside a linked worktree names that
    worktree, so seeding looked for gitignored files where they never exist and
    the new worktree nested under ``<linked>/.claude/worktrees/``.
    """

    @pytest.fixture
    def linked(self, repo: Path, tmp_path: Path) -> Path:
        path = tmp_path / "linked-session"
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "session", str(path)],
            check=True,
        )
        return path

    def _input(self, cwd: Path) -> dict:
        return {
            "hook_event_name": EventType.WORKTREE_CREATE.value,
            "cwd": str(cwd),
            "name": "Child",
            "prompt_id": "pid-123",
            "session_id": "sid-456",
        }

    def test_worktree_is_created_under_the_main_checkout_and_seeded_from_it(
        self, repo: Path, linked: Path, guard_config: Path
    ) -> None:
        (repo / ".env.local").write_text("SECRET=canonical\n", encoding="utf-8")
        assert not (linked / ".env.local").exists()

        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [{"path": ".env.local", "mode": SEED_MODE_COPY}]}
        result = handler.handle(self._input(linked))

        path = Path(result.worktree_path or "")
        assert str(path).startswith(f"{repo}/.claude/worktrees/")
        assert not (linked / ".claude" / "worktrees").exists()
        assert (path / ".env.local").read_text(encoding="utf-8") == "SECRET=canonical\n"

    def test_subdirectory_of_a_linked_worktree_anchors_to_the_main_checkout(
        self, repo: Path, linked: Path
    ) -> None:
        subdir = linked / "deep"
        subdir.mkdir()

        result = WorktreeCreateHandler().handle(self._input(subdir))

        assert str(Path(result.worktree_path or "")).startswith(f"{repo}/.claude/worktrees/")


class TestNestedWorktreeCreation:
    """Issue #161: a worktree created FROM a daemon-created worktree (symlink seeds)."""

    def _input(self, cwd: Path, name: str) -> dict:
        return {
            "hook_event_name": EventType.WORKTREE_CREATE.value,
            "cwd": str(cwd),
            "name": name,
            "prompt_id": f"pid-{name}",
            "session_id": "sid-456",
        }

    def _handler(self) -> WorktreeCreateHandler:
        handler = WorktreeCreateHandler()
        handler._seed = {
            "entries": [
                {"path": ".env.local", "mode": SEED_MODE_SYMLINK},
                {"path": "localdir", "mode": SEED_MODE_SYMLINK},
            ]
        }
        return handler

    @pytest.fixture
    def seeded_repo(self, repo: Path) -> Path:
        (repo / ".env.local").write_text("SECRET=canonical\n", encoding="utf-8")
        (repo / "localdir").mkdir()
        (repo / "localdir" / "f.txt").write_text("x\n", encoding="utf-8")
        return repo

    def test_inner_worktree_is_created_under_main_and_seeded_from_main(
        self, seeded_repo: Path
    ) -> None:
        outer = Path(self._handler().handle(self._input(seeded_repo, "outer")).worktree_path or "")
        assert (outer / ".env.local").is_symlink()

        inner = Path(self._handler().handle(self._input(outer, "inner")).worktree_path or "")

        assert inner.parent == seeded_repo / ".claude" / "worktrees"
        assert not (outer / ".claude" / "worktrees").exists()
        assert (inner / ".env.local").resolve() == (seeded_repo / ".env.local").resolve()
        assert (inner / "localdir").resolve() == (seeded_repo / "localdir").resolve()
        assert (inner / ".env.local").read_text(encoding="utf-8") == "SECRET=canonical\n"

    def test_seed_escaping_the_repository_is_still_rejected_from_a_nested_cwd(
        self, seeded_repo: Path, tmp_path: Path
    ) -> None:
        outside = tmp_path / "outside-secret"
        outside.write_text("nope\n", encoding="utf-8")
        (seeded_repo / "escape").symlink_to(outside)
        outer = Path(self._handler().handle(self._input(seeded_repo, "outer")).worktree_path or "")

        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [{"path": "escape", "mode": SEED_MODE_SYMLINK}]}
        assert "outside the repository root" in _refused(
            handler.handle(self._input(outer, "inner"))
        )

        assert not any(
            p.name.startswith("inner") for p in (seeded_repo / ".claude" / "worktrees").iterdir()
        )


class TestFailureNamesTheReason:
    """N53: exit 127 reached the user with git's reason (stderr) discarded."""

    def test_unavailable_git_reason_is_in_the_message(self, tmp_path: Path) -> None:
        failed = subprocess.CompletedProcess(
            ["git"], 127, "", "[Errno 2] No such file or directory: 'git'"
        )
        with patch(
            "claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler.run_git",
            return_value=failed,
        ):
            with pytest.raises(subprocess.CalledProcessError) as excinfo:
                WorktreeCreateHandler._git_worktree_add(str(tmp_path), tmp_path / "w", "b")

        assert "No such file or directory: 'git'" in str(excinfo.value)
        assert "127" in str(excinfo.value)

    def test_127_names_both_possible_origins_and_the_path_searched(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """127 is git's own status from a hook AND run_git's 'cannot spawn' code."""
        monkeypatch.setenv("PATH", "/n53/marker/bin")
        failed = subprocess.CompletedProcess(["git"], 127, "", "boom")
        with patch(
            "claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler.run_git",
            return_value=failed,
        ):
            with pytest.raises(subprocess.CalledProcessError) as excinfo:
                WorktreeCreateHandler._git_worktree_add(str(tmp_path), tmp_path / "w", "b")

        message = str(excinfo.value)
        assert "could not be spawned" in message
        assert "hook" in message
        assert "/n53/marker/bin" in message

    def test_other_statuses_carry_no_127_hint(self, tmp_path: Path) -> None:
        failed = subprocess.CompletedProcess(["git"], 128, "", "fatal: nope")
        with patch(
            "claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler.run_git",
            return_value=failed,
        ):
            with pytest.raises(subprocess.CalledProcessError) as excinfo:
                WorktreeCreateHandler._git_worktree_add(str(tmp_path), tmp_path / "w", "b")

        assert "fatal: nope" in str(excinfo.value)
        assert "could not be spawned" not in str(excinfo.value)

    def test_post_checkout_hook_missing_command_reproduces_127(self, repo: Path) -> None:
        """Reproduction: a hook naming a missing command makes git itself exit 127."""
        hook = repo / ".git" / "hooks" / "post-checkout"
        hook.write_text("#!/bin/sh\nn53-missing-command\n", encoding="utf-8")
        hook.chmod(0o755)

        handler = WorktreeCreateHandler()
        with pytest.raises(subprocess.CalledProcessError) as excinfo:
            handler.handle({"cwd": str(repo), "name": "n53", "session_id": "s"})

        assert excinfo.value.returncode == 127
        assert "n53-missing-command" in str(excinfo.value)
        assert "hook" in str(excinfo.value)


class TestSeedOptionPlumbing:
    """Plan 00267 Phase 2: the ``seed`` option is parsed LAZILY.

    The registry applies handler options by ``setattr`` *after* ``__init__``,
    so a constructor that parsed its options would always parse the default and
    never the project's configuration. These tests pin that the parse happens
    on first use and is memoised thereafter.
    """

    def test_unconfigured_handler_has_no_seed_entries(self) -> None:
        assert WorktreeCreateHandler()._seed_entries() == []

    def test_option_applied_after_init_is_honoured(self) -> None:
        handler = WorktreeCreateHandler()
        # Exactly how the registry delivers it: setattr onto the private name.
        handler._seed = {"entries": [".env.local"]}

        assert handler._seed_entries() == [SeedEntry(path=".env.local", mode=SEED_MODE_SYMLINK)]

    def test_per_entry_mode_survives_the_plumbing(self) -> None:
        handler = WorktreeCreateHandler()
        handler._seed = {
            "default_mode": SEED_MODE_SYMLINK,
            "entries": [".env.local", {"path": ".secrets", "mode": SEED_MODE_COPY}],
        }

        assert handler._seed_entries() == [
            SeedEntry(path=".env.local", mode=SEED_MODE_SYMLINK),
            SeedEntry(path=".secrets", mode=SEED_MODE_COPY),
        ]

    def test_parse_is_memoised(self) -> None:
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [".env.local"]}
        first = handler._seed_entries()

        # A later mutation is NOT re-read: the option is parsed once per
        # handler instance, matching the house lazy-memo idiom.
        handler._seed = {"entries": [".other"]}
        assert handler._seed_entries() is first

    def test_malformed_option_degrades_rather_than_raising(self) -> None:
        handler = WorktreeCreateHandler()
        handler._seed = ".env.local"  # the bare-string mistake
        assert handler._seed_entries() == []


class TestSeedingOnCreate:
    """Plan 00267 Phase 3: seeding is wired into creation, and fails before it."""

    def _input(self, cwd: Path, name: str = "Refactor Auth") -> dict:
        return {
            "hook_event_name": EventType.WORKTREE_CREATE.value,
            "cwd": str(cwd),
            "name": name,
            "prompt_id": "pid-123",
            "session_id": "sid-456",
        }

    def test_configured_entries_are_seeded_into_a_fresh_worktree(self, repo: Path) -> None:
        (repo / ".env.local").write_text("SECRET=canonical\n", encoding="utf-8")

        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [".env.local"]}
        result = handler.handle(self._input(repo))

        seeded = Path(result.worktree_path or "") / ".env.local"
        assert seeded.is_symlink()
        assert seeded.read_text(encoding="utf-8") == "SECRET=canonical\n"

    def test_copy_mode_is_honoured_end_to_end(self, repo: Path, guard_config: Path) -> None:
        (repo / ".env.local").write_text("SECRET=canonical\n", encoding="utf-8")

        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [{"path": ".env.local", "mode": SEED_MODE_COPY}]}
        result = handler.handle(self._input(repo))

        seeded = Path(result.worktree_path or "") / ".env.local"
        assert not seeded.is_symlink()
        assert seeded.read_text(encoding="utf-8") == "SECRET=canonical\n"

    def test_unconfigured_creation_seeds_nothing_and_still_works(self, repo: Path) -> None:
        handler = WorktreeCreateHandler()
        result = handler.handle(self._input(repo))
        assert Path(result.worktree_path or "").is_dir()

    def test_an_absent_entry_is_skipped_and_named_in_the_output(self, repo: Path) -> None:
        """N980: one absent gitignored file must not refuse every isolated agent."""
        (repo / ".env.local").write_text("SECRET=canonical\n", encoding="utf-8")
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [".env.missing", ".env.local"]}

        result = handler.handle(self._input(repo))

        worktree = Path(result.worktree_path or "")
        assert worktree.is_dir()
        assert (worktree / ".env.local").is_symlink()
        assert not (worktree / ".env.missing").is_symlink()
        assert result.guidance is not None
        assert ".env.missing" in result.guidance
        assert ".env.local" not in result.guidance
        assert "\n" not in result.guidance.strip()

    def test_an_entry_that_exists_but_cannot_be_placed_still_refuses(self, repo: Path) -> None:
        """No partial state: the directory must not exist after the failure."""
        (repo / ".env.dangling").symlink_to("nowhere-at-all")
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [".env.dangling"]}

        assert ".env.dangling" in _refused(handler.handle(self._input(repo)))

        worktrees = repo / ".claude" / "worktrees"
        assert not worktrees.exists() or not any(worktrees.iterdir())

    def test_a_failed_seed_leaves_no_creator_record_or_origin_marker(self, repo: Path) -> None:
        """A branch that no longer exists must not keep a creator record or origin marker."""
        handler = WorktreeCreateHandler()
        module = "claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler"
        with (
            patch(f"{module}.seed_worktree", side_effect=WorktreeSeedError("seed exploded")),
            # Keep the branch (and its git-config section) alive, so the records
            # themselves are what the test judges, not git's branch-delete cleanup.
            patch.object(WorktreeCreateHandler, "_delete_created_branch"),
            # Spies: the origin marker lives under .git/worktrees/<name>/, which the
            # worktree removal deletes, so only a spy proves it was never written.
            patch(f"{module}.mark_origin") as mark_origin_spy,
            patch(f"{module}.write_creator") as write_creator_spy,
        ):
            assert "seed exploded" in _refused(handler.handle(self._input(repo)))

        mark_origin_spy.assert_not_called()
        write_creator_spy.assert_not_called()
        records = subprocess.run(
            ["git", "-C", str(repo), "config", "--get-regexp", r"^branch\..*hooksdaemon"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert records.stdout == ""

    def test_a_non_seed_error_during_seeding_is_a_failed_seed(
        self, repo: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Any seeding exception undoes the add and denies, so no record-less worktree stays."""
        branches_before = _branch_names(repo)
        handler = WorktreeCreateHandler()
        module = "claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler"
        with (
            caplog.at_level(logging.ERROR),
            patch(f"{module}.seed_worktree", side_effect=OSError("audit log unwritable")),
            patch(f"{module}.mark_origin") as mark_origin_spy,
            patch(f"{module}.write_creator") as write_creator_spy,
        ):
            reason = _refused(handler.handle(self._input(repo)))

        assert "audit log unwritable" in reason
        mark_origin_spy.assert_not_called()
        write_creator_spy.assert_not_called()
        worktrees = repo / ".claude" / "worktrees"
        assert not worktrees.exists() or not any(worktrees.iterdir())
        assert _branch_names(repo) == branches_before
        errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert any(r.exc_info and "audit log unwritable" in str(r.exc_info[1]) for r in errors)

    def test_refire_does_not_reseed_over_the_agents_own_edits(
        self, repo: Path, guard_config: Path
    ) -> None:
        (repo / ".env.local").write_text("SECRET=canonical\n", encoding="utf-8")

        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [{"path": ".env.local", "mode": SEED_MODE_COPY}]}
        first = handler.handle(self._input(repo))

        seeded = Path(first.worktree_path or "") / ".env.local"
        seeded.write_text("SECRET=agent-edited\n", encoding="utf-8")

        handler.handle(self._input(repo))

        assert seeded.read_text(encoding="utf-8") == "SECRET=agent-edited\n"


class TestProtectedCopyOnCreate:
    """Plan 00613 Task 2.1: a copy of a protected source is refused before creation."""

    _VAULT = "." + "vault" + "-pass"

    def _input(self, cwd: Path) -> dict:
        return {
            "hook_event_name": EventType.WORKTREE_CREATE.value,
            "cwd": str(cwd),
            "name": "Protected Seed",
            "prompt_id": "pid-123",
            "session_id": "sid-456",
        }

    @staticmethod
    def _assert_nothing_created(repo: Path) -> None:
        worktrees = repo / ".claude" / "worktrees"
        assert not worktrees.exists() or not any(worktrees.iterdir())
        listed = subprocess.run(
            ["git", "-C", str(repo), "worktree", "list", "--porcelain"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        assert [line for line in listed.splitlines() if line.startswith("worktree ")] == [
            f"worktree {repo.resolve()}"
        ]

    def test_a_protected_copy_aborts_before_the_worktree_exists(
        self, repo: Path, guard_config: Path
    ) -> None:
        (repo / self._VAULT).write_text("hush\n", encoding="utf-8")
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [{"path": self._VAULT, "mode": SEED_MODE_COPY}]}

        assert "secret_file_guard" in _refused(handler.handle(self._input(repo)))

        self._assert_nothing_created(repo)

    def test_an_unreadable_config_refuses_a_copy_before_the_worktree_exists(
        self, repo: Path
    ) -> None:
        """No readable protected set (here: no daemon context) refuses every copy."""
        (repo / ".env.local").write_text("PLAIN=1\n", encoding="utf-8")
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [{"path": ".env.local", "mode": SEED_MODE_COPY}]}

        with patch.object(ProjectContext, "is_initialized", return_value=False):
            reason = _refused(handler.handle(self._input(repo)))
        assert "could not be read" in reason

        self._assert_nothing_created(repo)

    @staticmethod
    def _commit_seed(repo: Path, *paths: str) -> None:
        """Commit a daemon config whose seed list links ``paths`` (the F6 baseline)."""
        listed = "".join(f"            - path: {p}\n              mode: symlink\n" for p in paths)
        (repo / ".claude").mkdir(exist_ok=True)
        (repo / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '2.0'\nhandlers:\n  worktree_create:\n    worktree_create:\n"
            "      options:\n        seed:\n          entries:\n" + listed,
            encoding="utf-8",
        )
        subprocess.run(["git", "-C", str(repo), "add", ".claude/hooks-daemon.yaml"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "seed"], check=True)

    def test_a_link_only_config_needs_no_readable_protected_set(self, repo: Path) -> None:
        (repo / self._VAULT).write_text("hush\n", encoding="utf-8")
        self._commit_seed(repo, self._VAULT)
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [self._VAULT]}

        with patch.object(ProjectContext, "is_initialized", return_value=False):
            result = handler.handle(self._input(repo))

        assert (Path(result.worktree_path or "") / self._VAULT).is_symlink()

    def test_an_uncommitted_protected_link_aborts_before_the_worktree_exists(
        self, repo: Path, guard_config: Path
    ) -> None:
        """F6: creation applies the same committed-config check as ``seed-worktree``.

        The loaded seed list (a daemon restart after an uncommitted edit) names a
        protected path the config committed at HEAD does not list: refused, and
        nothing is created.
        """
        (repo / self._VAULT).write_text("hush\n", encoding="utf-8")
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [self._VAULT]}

        assert "committed" in _refused(handler.handle(self._input(repo)))

        self._assert_nothing_created(repo)

    def test_an_uncommitted_protected_link_aborts_whatever_the_daemon_config(
        self, repo: Path
    ) -> None:
        """The check reads the main checkout's config, not the daemon's (re-review R6)."""
        (repo / self._VAULT).write_text("hush\n", encoding="utf-8")
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [self._VAULT]}

        with patch.object(ProjectContext, "is_initialized", return_value=False):
            reason = _refused(handler.handle(self._input(repo)))
        assert "committed" in reason

        self._assert_nothing_created(repo)

    def test_an_unreadable_main_checkout_config_aborts_an_uncommitted_link(
        self, repo: Path, guard_config: Path
    ) -> None:
        """Re-review R6: the creation route fails closed on an unreadable config, too."""
        (repo / ".env.local").write_text("PLAIN=1\n", encoding="utf-8")
        (repo / ".claude" / "hooks-daemon.yaml").write_text("handlers: [x\n", encoding="utf-8")
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [".env.local"]}

        assert "could not be" in _refused(handler.handle(self._input(repo)))

        self._assert_nothing_created(repo)

    def test_a_detached_main_checkout_aborts_a_protected_link(
        self, repo: Path, guard_config: Path
    ) -> None:
        """Re-review R5: a commit checked out detached is no baseline at creation either."""
        (repo / self._VAULT).write_text("hush\n", encoding="utf-8")
        self._commit_seed(repo, self._VAULT)
        subprocess.run(["git", "-C", str(repo), "checkout", "-q", "--detach"], check=True)
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [self._VAULT]}

        assert "detached" in _refused(handler.handle(self._input(repo)))

        self._assert_nothing_created(repo)

    def test_both_routes_judge_with_the_main_checkout_config(
        self, repo: Path, tmp_path: Path
    ) -> None:
        """R6 parity: a daemon config that unprotects the path changes neither route.

        The daemon's own config (a worktree-root daemon's) drops nothing from the
        set the main checkout's config protects, so both routes refuse alike.
        """
        from claude_code_hooks_daemon.utils.worktree_seed_apply import (
            SeedApplyRefused,
            seed_existing_worktree,
        )

        (repo / "conf").mkdir()
        (repo / "conf" / "app.txt").write_text("hush\n", encoding="utf-8")
        self._commit_seed(repo)
        working = repo / ".claude" / "hooks-daemon.yaml"
        working.write_text(
            "version: '2.0'\nhandlers:\n"
            "  pre_tool_use:\n    secret_file_guard:\n      options:\n"
            "        protected_paths:\n          - conf/app.txt\n"
            "  worktree_create:\n    worktree_create:\n"
            "      options:\n        seed:\n          entries:\n"
            "            - path: conf\n              mode: symlink\n",
            encoding="utf-8",
        )
        daemon_config = tmp_path / "daemon-config" / ".claude" / "hooks-daemon.yaml"
        daemon_config.parent.mkdir(parents=True)
        daemon_config.write_text("version: '2.0'\n", encoding="utf-8")
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": ["conf"]}
        with (
            patch.object(ProjectContext, "is_initialized", return_value=True),
            patch.object(ProjectContext, "config_path", return_value=daemon_config),
        ):
            by_hook = _refused(handler.handle(self._input(repo)))

        hand_made = tmp_path / "hand-made"
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "hand", str(hand_made)],
            check=True,
        )
        with pytest.raises(SeedApplyRefused) as by_verb:
            seed_existing_worktree(hand_made, project_root=repo)

        assert str(by_verb.value) in by_hook
        assert "committed" in by_hook
        assert not (hand_made / "conf").exists()

    def test_both_routes_refuse_the_same_uncommitted_protected_entry(
        self, repo: Path, guard_config: Path, tmp_path: Path
    ) -> None:
        """F6 parity: the creation hook and ``seed-worktree`` share one refusal."""
        from claude_code_hooks_daemon.utils.worktree_seed_apply import (
            SeedApplyRefused,
            seed_existing_worktree,
        )

        (repo / self._VAULT).write_text("hush\n", encoding="utf-8")
        self._commit_seed(repo)  # a committed seed list that does not name it
        working = repo / ".claude" / "hooks-daemon.yaml"
        working.write_text(
            working.read_text(encoding="utf-8")
            + f"            - path: {self._VAULT}\n              mode: symlink\n",
            encoding="utf-8",
        )
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [self._VAULT]}
        by_hook = _refused(handler.handle(self._input(repo)))

        hand_made = tmp_path / "hand-made"
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "-q", "-b", "hand", str(hand_made)],
            check=True,
        )
        with pytest.raises(SeedApplyRefused) as by_verb:
            seed_existing_worktree(hand_made, project_root=repo)

        assert str(by_verb.value) in by_hook
        assert not (hand_made / self._VAULT).exists()

    def test_a_protected_link_is_audited_in_the_main_checkout(
        self, repo: Path, guard_config: Path
    ) -> None:
        """Plan 00613 Task 2.2: the handler wires the audit to the main checkout."""
        (repo / self._VAULT).write_text("hush\n", encoding="utf-8")
        self._commit_seed(repo, self._VAULT)
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [self._VAULT]}

        result = handler.handle(self._input(repo))

        lines = seed_link_audit_path(repo).read_text(encoding="utf-8").splitlines()
        assert len(lines) == 1
        record = json.loads(lines[0])
        assert record["outcome"] == "linked"
        assert record["path"] == self._VAULT
        assert record["worktree"] == result.worktree_path
        assert record["session_id"] == "sid-456"
        assert "hush" not in lines[0]

    def test_an_unreadable_config_audits_the_link_as_unclassified(self, repo: Path) -> None:
        (repo / ".env.local").write_text("PLAIN=1\n", encoding="utf-8")
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [".env.local"]}

        with patch.object(ProjectContext, "is_initialized", return_value=False):
            handler.handle(self._input(repo))

        lines = seed_link_audit_path(repo).read_text(encoding="utf-8").splitlines()
        assert [json.loads(line)["outcome"] for line in lines] == ["linked-unclassified"]


class TestSeedingGuidance:
    """Plan 00267 Phase 6: the resident guidance tracks the live config.

    Guidance is collected from ACTIVE handlers, so it is built after options
    are applied. That makes the seeding hazard statable only where it is real:
    a project with no seed entries pays no resident context for a footgun it
    cannot hit, and a project with them is told before it hits one.
    """

    def test_naming_guidance_is_always_present(self) -> None:
        guidance = WorktreeCreateHandler().get_claude_md() or ""

        assert "worktree_create" in guidance
        assert "semantic" in guidance.lower()

    def test_unconfigured_handler_says_nothing_about_seeding(self) -> None:
        guidance = WorktreeCreateHandler().get_claude_md() or ""

        assert "seed" not in guidance.lower()

    def test_guidance_names_the_venv_remedy_where_a_worktree_is_created(self) -> None:
        """Plan 00358: the harness makes the worktree without a venv, so say so here."""
        guidance = WorktreeCreateHandler().get_claude_md() or ""

        assert "./scripts/setup_worktree.sh" in guidance
        assert "untracked/venv" in guidance

    def test_symlink_write_through_hazard_is_stated_when_configured(self) -> None:
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [".env.local"]}

        guidance = handler.get_claude_md() or ""

        assert ".env.local" in guidance
        # The hazard an agent can actually trip: an edit inside the worktree is
        # NOT isolated, it lands in the main checkout.
        assert "symlink" in guidance.lower()
        assert "main checkout" in guidance.lower()

    def test_copy_drift_hazard_is_stated_when_a_copy_entry_is_configured(self) -> None:
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [{"path": ".secrets", "mode": SEED_MODE_COPY}]}

        guidance = handler.get_claude_md() or ""

        assert ".secrets" in guidance
        assert "copy" in guidance.lower()

    def test_guidance_names_the_reporting_command(self) -> None:
        handler = WorktreeCreateHandler()
        handler._seed = {"entries": [".env.local"]}

        assert "check-worktree-seed" in (handler.get_claude_md() or "")


class TestFailedAddLeavesNoOrphan:
    """Plan 00512: a failed or timed-out ``git worktree add`` is undone."""

    _INPUT: ClassVar[dict[str, str]] = {"name": "orphan", "prompt_id": "p", "session_id": "s"}

    @staticmethod
    def _branches(repo: Path) -> list[str]:
        out = subprocess.run(
            ["git", "-C", str(repo), "branch", "--format=%(refname:short)"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        return sorted(out.split())

    @staticmethod
    def _worktrees(repo: Path) -> list[str]:
        out = subprocess.run(
            ["git", "-C", str(repo), "worktree", "list", "--porcelain"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        return [line for line in out.splitlines() if line.startswith("worktree ")]

    @staticmethod
    def _hook(repo: Path, body: str) -> None:
        hook = repo / ".git" / "hooks" / "post-checkout"
        hook.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        hook.chmod(0o755)

    def test_failing_add_removes_the_worktree_and_its_branch(self, repo: Path) -> None:
        before_branches = self._branches(repo)
        before_worktrees = self._worktrees(repo)
        self._hook(repo, "exit 1")

        with pytest.raises(subprocess.CalledProcessError):
            WorktreeCreateHandler().handle({"cwd": str(repo), **self._INPUT})

        assert self._branches(repo) == before_branches
        assert self._worktrees(repo) == before_worktrees
        assert not (repo / ".claude" / "worktrees").exists() or not any(
            (repo / ".claude" / "worktrees").iterdir()
        )

    def test_timed_out_add_removes_the_worktree_and_its_branch(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        before_branches = self._branches(repo)
        before_worktrees = self._worktrees(repo)
        self._hook(repo, "sleep 2")
        monkeypatch.setattr(Timeout, "GIT_WORKTREE", 0.5)

        with pytest.raises(subprocess.CalledProcessError):
            WorktreeCreateHandler().handle({"cwd": str(repo), **self._INPUT})

        assert self._branches(repo) == before_branches
        assert self._worktrees(repo) == before_worktrees

    def test_a_branch_the_call_did_not_create_survives_the_failure(self, repo: Path) -> None:
        """``add -b`` refuses an existing branch; that branch is not this call's to delete."""
        from claude_code_hooks_daemon.core.worktree_naming import worktree_dir_name

        branch = worktree_dir_name("orphan", "p", "s")
        subprocess.run(["git", "-C", str(repo), "branch", branch], check=True)
        before = self._branches(repo)

        with pytest.raises(subprocess.CalledProcessError):
            WorktreeCreateHandler().handle({"cwd": str(repo), **self._INPUT})

        assert self._branches(repo) == before
        assert branch in before

    def test_a_cleanup_failure_does_not_mask_the_add_error(self, tmp_path: Path) -> None:
        failed = subprocess.CompletedProcess(["git"], 128, "", "fatal: the add failed")
        with patch(
            "claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler.run_git",
            return_value=failed,
        ):
            with pytest.raises(subprocess.CalledProcessError) as excinfo:
                WorktreeCreateHandler._git_worktree_add(str(tmp_path), tmp_path / "w", "b")

        assert "fatal: the add failed" in str(excinfo.value)


class TestUndoOfALockedPartialAdd:
    """Plan 00592 (GitHub #173): a killed add leaves the worktree locked ``initializing``."""

    @staticmethod
    def _git(repo: Path, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
        ).stdout

    def _partial(self, repo: Path, reason: str | None, new_branch: bool = True) -> Path:
        path = repo / ".claude" / "worktrees" / "w"
        if new_branch:
            self._git(repo, "worktree", "add", "-b", "wb", str(path))
        else:
            self._git(repo, "branch", "wb")
            self._git(repo, "worktree", "add", str(path), "wb")
        if reason is not None:
            self._git(repo, "worktree", "lock", "--reason", reason, str(path))
        return path

    def _branches(self, repo: Path) -> list[str]:
        return self._git(repo, "branch", "--format=%(refname:short)").split()

    def test_initializing_lock_is_released_and_everything_removed(self, repo: Path) -> None:
        path = self._partial(repo, "initializing")

        WorktreeCreateHandler._undo_failed_add(
            str(repo), path, "wb", False, self._git(repo, "rev-parse", "HEAD").strip()
        )

        assert not path.exists()
        assert "wb" not in self._branches(repo)
        assert str(path.resolve()) not in self._git(repo, "worktree", "list", "--porcelain")

    def test_foreign_lock_is_never_overridden_and_leftovers_are_named(self, repo: Path) -> None:
        path = self._partial(repo, "held by user")

        left = WorktreeCreateHandler._undo_failed_add(
            str(repo), path, "wb", False, self._git(repo, "rev-parse", "HEAD").strip()
        )

        assert path.exists()
        assert "wb" in self._branches(repo)
        assert "locked held by user" in self._git(repo, "worktree", "list", "--porcelain")
        assert str(path) in left
        assert "wb" in left

    def test_foreign_lock_error_text_names_path_and_branch(self, repo: Path) -> None:
        path = self._partial(repo, "held by user")
        failed = subprocess.CompletedProcess(["git"], 128, "", "fatal: add failed")
        seen_preexisting_probe: list[bool] = []

        def fake_run_git(
            cwd: Path, *args: str, timeout: float = 5.0
        ) -> subprocess.CompletedProcess[str]:
            from claude_code_hooks_daemon.utils.git_repo import run_git as real_run_git

            if args[:2] == ("worktree", "add"):
                return failed
            if args[:2] == ("show-ref", "--verify") and not seen_preexisting_probe:
                seen_preexisting_probe.append(True)  # first probe: the branch is "ours"
                return subprocess.CompletedProcess(["git"], 1, "", "")
            return real_run_git(cwd, *args, timeout=Timeout.GIT_WORKTREE_CLEANUP)

        with patch(
            "claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler.run_git",
            side_effect=fake_run_git,
        ):
            with pytest.raises(subprocess.CalledProcessError) as excinfo:
                WorktreeCreateHandler._git_worktree_add(str(repo), path, "wb")

        assert "fatal: add failed" in str(excinfo.value)
        assert str(path) in str(excinfo.value)
        assert "wb" in str(excinfo.value)

    def test_preexisting_branch_is_kept_when_lock_released(self, repo: Path) -> None:
        path = self._partial(repo, "initializing", new_branch=False)

        WorktreeCreateHandler._undo_failed_add(str(repo), path, "wb", True)

        # No start commit is recorded for a branch this run did not create, so the
        # registration cannot be shown to be this run's and is kept with its branch.
        assert path.exists()
        assert "wb" in self._branches(repo)

    def test_a_kept_branch_is_logged(self, repo: Path, caplog: pytest.LogCaptureFixture) -> None:
        """Existing or unknown: the undo keeps the branch and says so."""
        path = self._partial(repo, "initializing", new_branch=False)

        with caplog.at_level("INFO"):
            WorktreeCreateHandler._undo_failed_add(str(repo), path, "wb", True)

        assert any("keeping branch wb" in record.getMessage() for record in caplog.records)

    def test_unlocked_partial_worktree_is_removed(self, repo: Path) -> None:
        path = self._partial(repo, None)

        left = WorktreeCreateHandler._undo_failed_add(
            str(repo), path, "wb", False, self._git(repo, "rev-parse", "HEAD").strip()
        )

        assert not path.exists()
        assert "wb" not in self._branches(repo)
        assert left == ""


class TestUndoDeletesOnlyWhatThisRunCreated:
    """The branch undo never deletes on a guess: unknown means kept, a moved tip means kept."""

    _MODULE_RUN_GIT = (
        "claude_code_hooks_daemon.handlers.worktree_create.worktree_create_handler.run_git"
    )

    @staticmethod
    def _git(repo: Path, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
        ).stdout

    def _commit_off_head(self, repo: Path, message: str) -> str:
        return self._git(repo, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", message).strip()

    def _failing_add(
        self,
        repo: Path,
        *,
        probe_exit: int | None = None,
        create_first: bool = False,
        move_tip_to: str | None = None,
    ) -> None:
        """Run the add with a ``worktree add`` that fails (after really creating, if asked)."""
        from claude_code_hooks_daemon.utils.git_repo import run_git as real_run_git

        path = repo / ".claude" / "worktrees" / "w"

        def fake_run_git(
            cwd: Path, *args: str, timeout: float = 5.0
        ) -> subprocess.CompletedProcess[str]:
            if args[:2] == ("show-ref", "--verify") and probe_exit is not None:
                return subprocess.CompletedProcess(["git"], probe_exit, "", "")
            if args[:2] == ("worktree", "add"):
                if create_first:
                    real_run_git(cwd, *args, timeout=Timeout.GIT_WORKTREE_CLEANUP)
                if move_tip_to is not None:
                    self._git(repo, "update-ref", "refs/heads/wb", move_tip_to)
                return subprocess.CompletedProcess(["git"], 128, "", "fatal: add failed")
            return real_run_git(cwd, *args, timeout=Timeout.GIT_WORKTREE_CLEANUP)

        with patch(self._MODULE_RUN_GIT, side_effect=fake_run_git):
            with pytest.raises(subprocess.CalledProcessError):
                WorktreeCreateHandler._git_worktree_add(str(repo), path, "wb")

    def test_a_probe_that_times_out_keeps_the_existing_unmerged_branch(self, repo: Path) -> None:
        from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT

        unmerged = self._commit_off_head(repo, "u")
        self._git(repo, "update-ref", "refs/heads/wb", unmerged)

        self._failing_add(repo, probe_exit=GIT_TIMED_OUT)

        assert self._git(repo, "rev-parse", "refs/heads/wb").strip() == unmerged

    def test_a_probe_that_fails_to_spawn_keeps_the_existing_branch(self, repo: Path) -> None:
        unmerged = self._commit_off_head(repo, "u")
        self._git(repo, "update-ref", "refs/heads/wb", unmerged)

        self._failing_add(repo, probe_exit=127)

        assert self._git(repo, "rev-parse", "refs/heads/wb").strip() == unmerged

    def test_a_branch_this_run_created_is_still_undone(self, repo: Path) -> None:
        self._failing_add(repo, create_first=True)

        assert "wb" not in self._git(repo, "branch", "--format=%(refname:short)").split()

    def test_a_branch_whose_tip_moved_is_not_deleted(self, repo: Path) -> None:
        moved = self._commit_off_head(repo, "x")

        self._failing_add(repo, create_first=True, move_tip_to=moved)

        assert self._git(repo, "rev-parse", "refs/heads/wb").strip() == moved

    def test_no_known_start_commit_keeps_the_branch(self, repo: Path) -> None:
        self._git(repo, "branch", "wb")

        WorktreeCreateHandler._delete_created_branch(str(repo), "wb")

        assert "wb" in self._git(repo, "branch", "--format=%(refname:short)").split()
