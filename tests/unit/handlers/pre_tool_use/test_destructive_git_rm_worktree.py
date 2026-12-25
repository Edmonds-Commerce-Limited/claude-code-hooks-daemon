"""A recursive `rm` of a registered worktree is judged like `git worktree remove` (GitHub #904).

Real throwaway repositories: the judgement is the same code path as the git command, so
the fixtures mirror test_destructive_git_force_removal.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.handlers.pre_tool_use import destructive_git
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler

_GIT_IDENTITY = (
    "-c",
    "user.name=Test",
    "-c",
    "user.email=test@example.invalid",
    "-c",
    "commit.gpgsign=false",
)


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *_GIT_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _commit(repo: Path, name: str) -> None:
    (repo / name).write_text(name)
    _git(repo, "add", name)
    _git(repo, "commit", "-m", name)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Main checkout `repo`; linked worktrees `scratch/review/wt` (on branch `lane`)."""
    repo = tmp_path / "repo"
    _git(tmp_path, "init", "-b", "main", str(repo))
    (repo / ".gitignore").write_text("untracked/\n")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-m", "base")
    (tmp_path / "scratch" / "review").mkdir(parents=True)
    _git(repo, "worktree", "add", "-b", "lane", str(tmp_path / "scratch" / "review" / "wt"))
    return repo


@pytest.fixture
def wt(repo: Path) -> Path:
    return repo.parent / "scratch" / "review" / "wt"


@pytest.fixture
def handler() -> DestructiveGitHandler:
    return DestructiveGitHandler()


def _input(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def _run(handler: DestructiveGitHandler, command: str, cwd: Path) -> GatingResult:
    hook_input = _input(command, cwd)
    assert handler.matches(hook_input) is True
    return handler.handle(hook_input)


def _denied(handler: DestructiveGitHandler, command: str, cwd: Path) -> str:
    result = _run(handler, command, cwd)
    assert result.decision == Decision.DENY
    assert result.rule == RuleID.GIT_WORKTREE_REMOVE_FORCE
    return result.reason or ""


def _dirty(wt: Path) -> None:
    (wt / "notes.txt").write_text("work")


def _orphan_head(wt: Path) -> None:
    _git(wt, "checkout", "--detach")
    _commit(wt, "orphan")


class TestRmOfAWorktreeIsJudged:
    @pytest.mark.parametrize(
        "flags", ["-rf", "-fr", "-r", "-R", "--recursive", "-r -f", "--force --recursive", "-rf --"]
    )
    def test_a_dirty_worktree_is_denied_for_every_recursive_spelling(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, flags: str
    ) -> None:
        _dirty(wt)
        reason = _denied(handler, f"rm {flags} {wt}", repo)
        assert str(wt) in reason
        assert "notes.txt" in reason

    def test_a_parent_directory_holding_the_worktree_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _dirty(wt)
        reason = _denied(handler, f"rm -rf {wt.parent.parent}", repo)
        assert str(wt) in reason

    def test_the_issue_case_an_unheld_detached_head_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _orphan_head(wt)
        reason = _denied(handler, f"rm -rf {wt.parent.parent}", repo)
        assert "1 commit" in reason

    def test_each_affected_worktree_is_named(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        second = wt.parent / "wt2"
        _git(repo, "worktree", "add", "-b", "lane2", str(second))
        _dirty(wt)
        (second / "other.txt").write_text("work")
        reason = _denied(handler, f"rm -rf {wt.parent}", repo)
        assert str(wt) in reason
        assert str(second) in reason
        assert "other.txt" in reason

    def test_a_batched_command_cannot_ride_beside_other_commands(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _dirty(wt)
        _denied(handler, f"echo start && rm -rf {wt.parent} ; echo done", repo)

    def test_one_dirty_target_among_several_denies(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, tmp_path: Path
    ) -> None:
        _dirty(wt)
        (tmp_path / "plain").mkdir()
        _denied(handler, f"rm -rf {tmp_path / 'plain'} {wt}", repo)

    def test_a_relative_path_with_dotdot_is_resolved_against_the_cwd(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _dirty(wt)
        _denied(handler, "rm -rf ../scratch/review/../review/wt", repo)

    def test_a_cd_before_the_rm_places_a_relative_target(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _dirty(wt)
        _denied(handler, f"cd {wt.parent.parent} && rm -rf review", repo)

    def test_a_symlinked_parent_is_resolved(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, tmp_path: Path
    ) -> None:
        _dirty(wt)
        (tmp_path / "alias").symlink_to(wt.parent.parent, target_is_directory=True)
        _denied(handler, f"rm -rf {tmp_path / 'alias' / 'review'}", repo)

    def test_the_command_may_run_from_inside_the_worktree(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _dirty(wt)
        _denied(handler, "rm -rf .", wt)

    def test_a_glob_that_matches_the_worktree_is_expanded(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _dirty(wt)
        _denied(handler, f"rm -rf {wt.parent}/w*", repo)

    def test_an_unreadable_target_under_a_worktree_directory_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        reason = _denied(handler, f"rm -rf {wt.parent}/$NAME", repo)
        assert "could not be verified" in reason

    def test_a_substitution_in_the_target_is_unverifiable_too(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        reason = _denied(handler, f"rm -rf {wt.parent}/$(ls)", repo)
        assert "could not be verified" in reason


class TestRmThatLosesNothing:
    def test_a_clean_worktree_is_allowed_with_a_prune_advisory(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        result = _run(handler, f"rm -rf {wt}", repo)
        assert result.decision == Decision.ALLOW
        advisory = "\n".join(result.context)
        assert str(wt) in advisory
        assert "git worktree prune" in advisory

    def test_a_clean_worktree_beside_a_dirty_one_is_denied_for_the_dirty_one_only(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        second = wt.parent / "wt2"
        _git(repo, "worktree", "add", "-b", "lane2", str(second))
        (second / "x.txt").write_text("work")
        reason = _denied(handler, f"rm -rf {wt.parent}", repo)
        assert "x.txt" in reason

    def test_a_regenerable_ignored_directory_inside_a_worktree_is_not_a_removal(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        (wt / "build").mkdir()
        hook_input = _input(f"rm -rf {wt / 'build'}", repo)
        assert handler.matches(hook_input) is False

    @pytest.mark.parametrize(
        "command",
        [
            "rm -f {plain}/file.txt",
            "rm {plain}/file.txt",
            "rm -rf {plain}",
            "rm -rf {repo}/build",
            "rm {wt}",
            "rm -f {wt}",
            "rm -d {wt}",
        ],
    )
    def test_plain_rms_and_non_recursive_rms_are_not_ours(
        self,
        handler: DestructiveGitHandler,
        repo: Path,
        wt: Path,
        tmp_path: Path,
        command: str,
    ) -> None:
        plain = tmp_path / "plain"
        plain.mkdir()
        (plain / "file.txt").write_text("x")
        (repo / "build").mkdir()
        assert handler.matches(_input(command.format(plain=plain, repo=repo, wt=wt), repo)) is False

    def test_a_pure_variable_target_is_allowed_when_no_worktree_is_under_the_cwd(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        assert handler.matches(_input("rm -rf $TMPDIR_FOR_BUILD", repo)) is False

    def test_a_variable_holding_the_path_of_a_dirty_worktree_elsewhere_is_a_known_gap(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """GitHub #959: only the running shell knows the value, and refusing every variable
        refused the ordinary clean-up of a `mktemp -d` folder. The rule's text says so."""
        _dirty(wt)
        monkeypatch.setenv("X", str(wt))
        assert handler.matches(_input('rm -rf "$X"', repo)) is False
        rule = next(
            rule for rule in handler.get_rules() if rule.rule_id == RuleID.GIT_WORKTREE_REMOVE_FORCE
        )
        assert "a value set elsewhere is not known here" in rule.verbose

    @pytest.fixture
    def dot_wt(self, repo: Path) -> Path:
        """A dirty worktree under the hidden `.claude/` directory of the repository root."""
        path = repo / ".claude" / "worktrees" / "wt"
        _git(repo, "worktree", "add", "-b", "dotlane", str(path))
        _dirty(path)
        return path

    @pytest.mark.parametrize("command", ["rm -rf *", "rm -rf ./*"])
    def test_a_star_does_not_reach_a_dot_directory(
        self, handler: DestructiveGitHandler, repo: Path, dot_wt: Path, command: str
    ) -> None:
        assert handler.matches(_input(command, repo)) is False

    @pytest.mark.parametrize("command", ["rm -rf .*", "rm -rf .c*", "rm -rf .claude/*"])
    def test_a_pattern_naming_the_dot_reaches_it(
        self, handler: DestructiveGitHandler, repo: Path, dot_wt: Path, command: str
    ) -> None:
        _denied(handler, command, repo)

    def test_a_glob_matching_no_worktree_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, tmp_path: Path
    ) -> None:
        (tmp_path / "plain").mkdir()
        assert handler.matches(_input(f"rm -rf {tmp_path}/pla*", repo)) is False

    def test_a_symlink_to_a_worktree_removes_only_the_link(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, tmp_path: Path
    ) -> None:
        _dirty(wt)
        link = tmp_path / "link"
        link.symlink_to(wt, target_is_directory=True)
        assert handler.matches(_input(f"rm -rf {link}", repo)) is False

    def test_the_main_checkout_is_out_of_scope(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        (repo / "dirty.txt").write_text("work")
        assert handler.matches(_input(f"rm -rf {repo / 'dirty.txt'}", repo)) is False

    def test_a_directory_that_is_not_in_a_repository_is_allowed(
        self, handler: DestructiveGitHandler, tmp_path: Path
    ) -> None:
        outside = tmp_path / "outside"
        outside.mkdir()
        assert handler.matches(_input("rm -rf stuff", outside)) is False

    def test_mode_off_does_not_judge_an_rm(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        handler._branches = BranchesConfig.model_validate({"force_removal": {"mode": "off"}})
        _dirty(wt)
        assert handler.matches(_input(f"rm -rf {wt}", repo)) is False


class TestCost:
    def test_git_is_not_asked_for_a_command_without_a_recursive_rm(
        self,
        handler: DestructiveGitHandler,
        repo: Path,
        wt: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls: list[tuple[str, ...]] = []
        real = destructive_git.run_git

        def spy(directory: Path, *args: str, **kwargs: Any) -> Any:
            calls.append(args)
            return real(directory, *args, **kwargs)

        monkeypatch.setattr(destructive_git, "run_git", spy)
        for command in (f"rm -f {wt}/a", f"rm {wt}", "ls -la", "echo rm -rf x"):
            assert handler.matches(_input(command, repo)) is False
        assert calls == []


class TestWrappedAndExpandedTargets:
    @pytest.mark.parametrize(
        "prefix",
        ["command", "sudo", "env", "env A=1", "timeout 5", "nice", "nice -n 5", "xargs"],
    )
    def test_an_rm_behind_a_wrapper_is_judged(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, prefix: str
    ) -> None:
        _dirty(wt)
        _denied(handler, f"{prefix} rm -rf {wt.parent}", repo)

    @pytest.mark.parametrize("spelling", ["$HOME/scratch", '"$HOME/scratch"', "${HOME}/scratch"])
    def test_a_home_relative_target_is_judged(
        self,
        handler: DestructiveGitHandler,
        repo: Path,
        wt: Path,
        monkeypatch: pytest.MonkeyPatch,
        spelling: str,
    ) -> None:
        monkeypatch.setenv("HOME", str(repo.parent))
        _dirty(wt)
        _denied(handler, f"rm -rf {spelling}", repo)

    def test_pwd_is_the_directory_the_command_runs_in(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _dirty(wt)
        _denied(handler, "rm -rf $PWD", wt)

    def test_another_leading_variable_is_allowed_with_an_advisory_naming_the_worktree(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        """An unresolved leading variable is advised on, not denied.

        Its value may be absolute, so anchoring the doubt at the cwd is unsound both ways:
        it denied `rm -rf "$tmp"` after `mktemp -d` on every seat whose checkout holds
        worktrees, yet allowed the same command run from elsewhere when the variable
        named a worktree. The advisory names the worktrees a relative value would reach.
        """
        _dirty(wt)
        result = _run(handler, "rm -rf $SOMEWHERE", wt)
        assert result.decision == Decision.ALLOW
        advisory = "\n".join(result.context)
        assert str(wt) in advisory
        assert "git worktree remove" in advisory

    def test_a_variable_assigned_a_literal_earlier_is_judged_as_that_path(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path
    ) -> None:
        _dirty(wt)
        reason = _denied(handler, f'd={wt}; rm -rf "$d"', repo)
        assert str(wt) in reason
        assert "notes.txt" in reason

    @pytest.fixture
    def inner(self, repo: Path) -> list[Path]:
        """Two dirty worktrees inside the main checkout, as `untracked/worktrees/*` are."""
        paths = [repo / "untracked" / "worktrees" / name for name in ("w1", "w2")]
        for index, path in enumerate(paths):
            _git(repo, "worktree", "add", "-b", f"inner{index}", str(path))
            _dirty(path)
        return paths

    def test_an_rm_of_a_fresh_mktemp_directory_is_allowed_with_the_advisory(
        self, handler: DestructiveGitHandler, repo: Path, inner: list[Path]
    ) -> None:
        result = _run(handler, 'tmp=$(mktemp -d) && rm -rf "$tmp"', repo)
        assert result.decision == Decision.ALLOW
        assert str(inner[0]) in "\n".join(result.context)

    def test_a_variable_after_a_literal_stem_matching_no_worktree_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, inner: list[Path]
    ) -> None:
        (repo / "build-1").mkdir()
        assert handler.matches(_input("rm -rf build-$VERSION", repo)) is False

    def test_a_variable_after_a_stem_that_can_match_a_worktree_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, inner: list[Path]
    ) -> None:
        reason = _denied(handler, "rm -rf untracked/worktrees/w$N", repo)
        assert "could not be verified" in reason

    def test_a_quoted_variable_names_each_worktree_it_could_reach(
        self, handler: DestructiveGitHandler, repo: Path, inner: list[Path]
    ) -> None:
        result = _run(handler, 'rm -rf "$X"', repo)
        assert result.decision == Decision.ALLOW
        advisory = "\n".join(result.context)
        assert all(str(path) in advisory for path in inner)

    def test_a_trailing_slash_empties_the_worktree_a_symlink_points_at(
        self, handler: DestructiveGitHandler, repo: Path, wt: Path, tmp_path: Path
    ) -> None:
        _dirty(wt)
        (tmp_path / "wtlink").symlink_to(wt, target_is_directory=True)
        reason = _denied(handler, f"rm -rf {tmp_path / 'wtlink'}/", repo)
        assert str(wt) in reason
        assert handler.matches(_input(f"rm -rf {tmp_path / 'wtlink'}", repo)) is False


class TestListingFailures:
    @staticmethod
    def _failing_listing(monkeypatch: pytest.MonkeyPatch, returncode: int, stderr: str) -> None:
        real = destructive_git.run_git

        def fake(directory: Path, *args: str, **kwargs: Any) -> Any:
            if args[:2] == ("worktree", "list"):
                return subprocess.CompletedProcess(args, returncode, "", stderr)
            return real(directory, *args, **kwargs)

        monkeypatch.setattr(destructive_git, "run_git", fake)

    def test_not_a_repository_allows(
        self, handler: DestructiveGitHandler, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._failing_listing(monkeypatch, 128, "fatal: not a git repository (or any parent)")
        assert handler.matches(_input("rm -rf build", tmp_path)) is False

    @pytest.mark.parametrize(
        ("returncode", "stderr"),
        [(128, "fatal: unable to read config"), (1, "boom"), (124, "timed out")],
    )
    def test_any_other_failure_is_unverifiable(
        self,
        handler: DestructiveGitHandler,
        repo: Path,
        monkeypatch: pytest.MonkeyPatch,
        returncode: int,
        stderr: str,
    ) -> None:
        self._failing_listing(monkeypatch, returncode, stderr)
        reason = _denied(handler, "rm -rf build", repo)
        assert "could not be verified" in reason

    def test_only_the_missing_directory_error_is_narrowed(
        self, handler: DestructiveGitHandler, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("judgement bug")

        monkeypatch.setattr(destructive_git, "_rm_worktree_verdict", boom)
        with pytest.raises(RuntimeError, match="judgement bug"):
            handler.matches(_input("rm -rf build", repo))
