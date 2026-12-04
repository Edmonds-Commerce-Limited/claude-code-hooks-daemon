"""A bare ``git worktree prune`` and a ``worktree remove`` of the other side's record (Plan 00646 Task 1.3).

A checkout shared by a container and its host records worktree links in whichever
form created them, so from one side the other side's live worktrees look missing.
Real git repositories whose records are rewritten to a foreign root.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.worktree_side import mark_origin
from claude_code_hooks_daemon.handlers.pre_tool_use import destructive_git
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

FOREIGN_ROOT = "/nonexistent-root"
RULE = RuleID.GIT_WORKTREE_PRUNE_OTHER_SIDE


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def main_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    (repo / "f.txt").write_text("x")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


def _add(repo: Path, name: str) -> Path:
    path = repo / "wts" / name
    _git(repo, "worktree", "add", "-q", "-b", name, str(path))
    return path


def _foreign(repo: Path, name: str) -> Path:
    """A worktree recorded in the other side's form: missing here, live there."""
    wt = _add(repo, name)
    (wt / ".git").write_text(f"gitdir: {FOREIGN_ROOT}/.git/worktrees/{name}\n")
    recorded = Path(f"{FOREIGN_ROOT}/wts/{name}")
    (repo / ".git" / "worktrees" / name / "gitdir").write_text(f"{recorded}/.git\n")
    return recorded


@pytest.fixture
def handler() -> DestructiveGitHandler:
    return DestructiveGitHandler()


def _input(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _judge(handler: DestructiveGitHandler, command: str, cwd: Path) -> tuple[Decision, str, str]:
    hook_input = _input(command, cwd)
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    return result.decision, result.rule or "", result.reason or ""


class TestPrune:
    def test_denied_when_a_record_is_foreign_side(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        recorded = _foreign(main_repo, "wt-foreign")
        decision, rule, reason = _judge(handler, "git worktree prune", main_repo)
        assert decision == Decision.DENY
        assert rule == RULE
        assert str(recorded) in reason
        assert "foreign-side" in reason
        assert "hooks-daemon worktree-prune" in reason

    @pytest.mark.parametrize(
        "flags", ["", " -v", " --verbose", " --expire=now", " -v --expire 1.day"]
    )
    def test_denied_with_flags(
        self, handler: DestructiveGitHandler, main_repo: Path, flags: str
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        decision, rule, _ = _judge(handler, f"git worktree prune{flags}", main_repo)
        assert (decision, rule) == (Decision.DENY, RULE)

    def test_denied_for_an_unverifiable_record(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        wt = _add(main_repo, "wt-unmarked")
        shutil.rmtree(wt)
        decision, rule, reason = _judge(handler, "git worktree prune", main_repo)
        assert (decision, rule) == (Decision.DENY, RULE)
        assert str(wt) in reason
        assert "unverifiable" in reason
        assert f"if you know {wt} is gone on every side, `git worktree remove {wt}`" in reason
        assert "hooks-daemon worktree-prune" in reason

    def test_the_per_record_route_is_not_offered_for_a_foreign_side_record(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        _, _, reason = _judge(handler, "git worktree prune", main_repo)
        assert "if you know" not in reason

    @pytest.mark.parametrize("flags", ["--expire=n", "-v", "--expire 1.day -v", "--verbose"])
    def test_flags_that_are_not_a_dry_run_are_still_denied(
        self, handler: DestructiveGitHandler, main_repo: Path, flags: str
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        decision, rule, _ = _judge(handler, f"git worktree prune {flags}", main_repo)
        assert (decision, rule) == (Decision.DENY, RULE)

    def test_an_unknown_cwd_names_the_safe_route(self, handler: DestructiveGitHandler) -> None:
        hook_input = {"tool_name": "Bash", "tool_input": {"command": "git worktree prune"}}
        note = handler._worktree_side_note("git worktree prune", hook_input)
        assert note is not None
        assert "hooks-daemon worktree-prune" in note

    def test_allowed_with_no_foreign_record(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        _add(main_repo, "wt-live")
        decision, rule, _ = _judge(handler, "git worktree prune", main_repo)
        assert decision == Decision.ALLOW
        assert rule == ""

    def test_allowed_when_the_only_other_record_is_truly_gone(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        wt = _add(main_repo, "wt-gone")
        mark_origin(wt, main_repo)
        shutil.rmtree(wt)
        decision, _, _ = _judge(handler, "git worktree prune", main_repo)
        assert decision == Decision.ALLOW

    @pytest.mark.parametrize("flag", ["-n", "--dry-run", "-nv", "-v -n"])
    def test_dry_run_changes_nothing_and_is_allowed(
        self, handler: DestructiveGitHandler, main_repo: Path, flag: str
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        decision, _, _ = _judge(handler, f"git worktree prune {flag}", main_repo)
        assert decision == Decision.ALLOW

    def test_allowed_when_every_foreign_record_is_locked(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        recorded = _foreign(main_repo, "wt-held")
        _git(main_repo, "worktree", "lock", "--reason", "owner hold", str(recorded))
        decision, _, _ = _judge(handler, "git worktree prune", main_repo)
        assert decision == Decision.ALLOW

    def test_denied_when_only_some_foreign_records_are_locked(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        held = _foreign(main_repo, "wt-held")
        open_ = _foreign(main_repo, "wt-open")
        _git(main_repo, "worktree", "lock", "--reason", "owner hold", str(held))
        _, _, reason = _judge(handler, "git worktree prune", main_repo)
        assert str(open_) in reason
        assert str(held) not in reason

    def test_git_dash_c_targets_the_named_repository(
        self, handler: DestructiveGitHandler, main_repo: Path, tmp_path: Path
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        decision, rule, _ = _judge(handler, f"git -C {main_repo} worktree prune", elsewhere)
        assert (decision, rule) == (Decision.DENY, RULE)

    def test_a_cd_in_the_chain_targets_the_repository(
        self, handler: DestructiveGitHandler, main_repo: Path, tmp_path: Path
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        decision, rule, _ = _judge(handler, f"cd {main_repo} && git worktree prune", tmp_path)
        assert (decision, rule) == (Decision.DENY, RULE)

    def test_dash_c_to_a_clean_repository_is_allowed_beside_a_dirty_cwd(
        self, handler: DestructiveGitHandler, main_repo: Path, tmp_path: Path
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        clean = tmp_path / "clean"
        clean.mkdir()
        _git(clean, "init", "-q", "-b", "main")
        decision, _, _ = _judge(handler, f"git -C {clean} worktree prune", main_repo)
        assert decision == Decision.ALLOW

    def test_run_from_a_linked_worktree(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        here = _add(main_repo, "wt-here")
        decision, rule, _ = _judge(handler, "git worktree prune", here)
        assert (decision, rule) == (Decision.DENY, RULE)

    def test_classification_failure_denies_as_could_not_verify(
        self, handler: DestructiveGitHandler, tmp_path: Path
    ) -> None:
        decision, rule, reason = _judge(
            handler, f"git -C {tmp_path / 'not-a-repo'} worktree prune", tmp_path
        )
        assert (decision, rule) == (Decision.DENY, RULE)
        assert "could not be verified" in reason

    def test_an_unplaceable_directory_denies_as_could_not_verify(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        decision, rule, reason = _judge(handler, 'git -C "$SOME_DIR" worktree prune', main_repo)
        assert (decision, rule) == (Decision.DENY, RULE)
        assert "could not be verified" in reason


class TestRemove:
    def test_a_foreign_record_by_its_recorded_path_is_denied(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        recorded = _foreign(main_repo, "wt-foreign")
        decision, rule, reason = _judge(handler, f"git worktree remove {recorded}", main_repo)
        assert (decision, rule) == (Decision.DENY, RULE)
        assert str(recorded) in reason
        assert "other side" in reason

    @pytest.mark.parametrize("flags", ["--force", "-f", "-f -f", "--force --force"])
    def test_forced_is_denied_too(
        self, handler: DestructiveGitHandler, main_repo: Path, flags: str
    ) -> None:
        recorded = _foreign(main_repo, "wt-foreign")
        decision, rule, _ = _judge(handler, f"git worktree remove {flags} {recorded}", main_repo)
        assert (decision, rule) == (Decision.DENY, RULE)

    def test_a_trailing_name_git_resolves_by_suffix_is_denied(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        decision, rule, _ = _judge(handler, "git worktree remove wt-foreign", main_repo)
        assert (decision, rule) == (Decision.DENY, RULE)

    def test_the_local_form_of_a_foreign_record_is_denied(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        local = main_repo / "wts" / "wt-foreign"
        decision, rule, _ = _judge(handler, f"git worktree remove {local}", main_repo)
        assert (decision, rule) == (Decision.DENY, RULE)

    def test_an_unverifiable_record_may_be_removed_by_naming_it(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        wt = _add(main_repo, "wt-unmarked")
        shutil.rmtree(wt)
        decision, rule, _ = _judge(handler, f"git worktree remove {wt}", main_repo)
        assert (decision, rule) == (Decision.ALLOW, "")

    @pytest.mark.parametrize(
        "operand", ["../wts/wt-foreign", "../wts/wt-foreign/", "./../sub/../wts/wt-foreign"]
    )
    def test_a_dotdot_operand_is_resolved_like_git_does(
        self, handler: DestructiveGitHandler, main_repo: Path, operand: str
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        sub = main_repo / "sub"
        sub.mkdir()
        decision, rule, _ = _judge(handler, f"git worktree remove {operand}", sub)
        assert (decision, rule) == (Decision.DENY, RULE)

    def test_a_trailing_slash_does_not_hide_the_record(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        recorded = _foreign(main_repo, "wt-foreign")
        decision, rule, _ = _judge(handler, f"git worktree remove {recorded}/", main_repo)
        assert (decision, rule) == (Decision.DENY, RULE)

    def test_dash_c_into_a_subdirectory_resolves_the_operand_there(
        self, handler: DestructiveGitHandler, main_repo: Path, tmp_path: Path
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        (main_repo / "sub").mkdir()
        command = f"git -C {main_repo / 'sub'} worktree remove ../wts/wt-foreign"
        decision, rule, _ = _judge(handler, command, tmp_path)
        assert (decision, rule) == (Decision.DENY, RULE)

    def test_a_cd_into_a_subdirectory_resolves_the_operand_there(
        self, handler: DestructiveGitHandler, main_repo: Path, tmp_path: Path
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        (main_repo / "sub").mkdir()
        command = f"cd {main_repo / 'sub'} && git worktree remove ../wts/wt-foreign"
        decision, rule, _ = _judge(handler, command, tmp_path)
        assert (decision, rule) == (Decision.DENY, RULE)

    def test_a_missing_detached_record_holding_an_unreferenced_commit_is_denied(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        wt = main_repo / "wts" / "wt-detached"
        _git(main_repo, "worktree", "add", "-q", "--detach", str(wt))
        (wt / "g.txt").write_text("only here")
        _git(wt, "add", "g.txt")
        _git(wt, "-c", "user.email=t@e.com", "-c", "user.name=t", "commit", "-q", "-m", "orphan")
        shutil.rmtree(wt)
        decision, rule, reason = _judge(handler, f"git worktree remove {wt}", main_repo)
        assert (decision, rule) == (Decision.DENY, RuleID.GIT_WORKTREE_REMOVE_FORCE)
        assert "wt-detached" in reason

    def test_a_missing_record_whose_head_a_branch_holds_is_allowed(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        wt = main_repo / "wts" / "wt-held"
        _git(main_repo, "worktree", "add", "-q", "--detach", str(wt))
        head = _git(wt, "rev-parse", "HEAD").strip()
        _git(main_repo, "branch", "holder", head)
        shutil.rmtree(wt)
        decision, rule, _ = _judge(handler, f"git worktree remove {wt}", main_repo)
        assert (decision, rule) == (Decision.ALLOW, "")

    def test_a_missing_record_that_cannot_be_classified_is_denied_with_the_cause(
        self,
        handler: DestructiveGitHandler,
        main_repo: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        wt = _add(main_repo, "wt-unclassified")
        shutil.rmtree(wt)

        def failing(directory: Path, operand: str) -> None:
            raise RuntimeError("injected listing failure")

        monkeypatch.setattr(destructive_git, "missing_registered_record", failing)
        decision, _, reason = _judge(handler, f"git worktree remove {wt}", main_repo)
        assert decision == Decision.DENY
        assert "injected listing failure" in reason

    def test_a_dotdot_operand_naming_an_unverifiable_record_is_allowed(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        wt = _add(main_repo, "wt-unmarked")
        shutil.rmtree(wt)
        sub = main_repo / "sub"
        sub.mkdir()
        decision, _, _ = _judge(handler, "git worktree remove ../wts/wt-unmarked", sub)
        assert decision == Decision.ALLOW

    def test_a_live_worktree_is_not_this_rules_business(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        live = _add(main_repo, "wt-live")
        _, rule, _ = _judge(handler, f"git worktree remove {live}", main_repo)
        assert rule != RULE

    def test_removing_the_live_worktree_is_still_judged_by_the_other_rules(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        live = _add(main_repo, "wt-live")
        (live / "dirty.txt").write_text("unsaved")
        _, rule, _ = _judge(handler, f"git worktree remove --force {live}", main_repo)
        assert rule == RuleID.GIT_WORKTREE_REMOVE_FORCE

    def test_classification_failure_denies_as_could_not_verify(
        self, handler: DestructiveGitHandler, tmp_path: Path
    ) -> None:
        decision, rule, reason = _judge(
            handler, f"git -C {tmp_path / 'not-a-repo'} worktree remove {tmp_path / 'x'}", tmp_path
        )
        assert (decision, rule) == (Decision.DENY, RULE)
        assert "could not be verified" in reason


class TestScope:
    @pytest.mark.parametrize(
        "command", ["git worktree list", "git worktree add ../x", "git status"]
    )
    def test_other_worktree_commands_are_not_judged_by_this_rule(
        self, handler: DestructiveGitHandler, main_repo: Path, command: str
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        hook_input = _input(command, main_repo)
        if handler.matches(hook_input):
            assert handler.handle(hook_input).rule != RULE

    def test_prose_naming_the_command_is_not_a_command(
        self, handler: DestructiveGitHandler, main_repo: Path
    ) -> None:
        _foreign(main_repo, "wt-foreign")
        hook_input = _input("echo 'do not run git worktree prune here'", main_repo)
        assert handler.matches(hook_input) is False

    def test_the_rule_is_listed_with_teaching_text(self, handler: DestructiveGitHandler) -> None:
        rule = next(r for r in handler.get_rules() if r.rule_id == RULE)
        assert "worktree-prune" in rule.fix
        assert "hooks-daemon worktree-prune" in rule.verbose

    def test_acceptance_test_command_is_denied(self, handler: DestructiveGitHandler) -> None:
        acceptance = next(
            t for t in handler.get_acceptance_tests() if "worktree prune" in t.title.lower()
        )
        assert acceptance.expected_decision == Decision.DENY
