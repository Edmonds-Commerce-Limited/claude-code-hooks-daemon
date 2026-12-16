"""`git checkout [--detach] <commit>` in a clean linked worktree discards nothing.

Switching a clean detached read-only worktree to another commit is how bisecting is
done. It is allowed only when the tree holds no modified or staged tracked file, the
operand names no path, and no `-f`/`--force`/`--merge` is given. Untracked files are
not lost either: git itself refuses a checkout that would overwrite one.
"""

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision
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


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    """A linked worktree detached at the first of three commits of `f.txt`."""
    main = tmp_path / "main"
    _git(tmp_path, "init", "-q", "-b", "main", str(main))
    for number in (1, 2, 3):
        (main / "f.txt").write_text(f"version {number}\n")
        _git(main, "add", "f.txt")
        _git(main, "commit", "-q", "-m", f"v{number}")
    linked = tmp_path / "linked"
    _git(main, "worktree", "add", "-q", "--detach", str(linked), "HEAD~2")
    return linked


@pytest.fixture
def handler() -> DestructiveGitHandler:
    return DestructiveGitHandler()


def _verdict(handler: DestructiveGitHandler, command: str, cwd: Path) -> tuple[Decision, str]:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    if not handler.matches(hook_input):
        return Decision.ALLOW, ""
    result = handler.handle(hook_input)
    return result.decision, result.rule or ""


def _denied(handler: DestructiveGitHandler, command: str, cwd: Path) -> None:
    assert _verdict(handler, command, cwd) == (Decision.DENY, RuleID.GIT_CHECKOUT_DISCARD)


class TestACleanDetachedWorktreeMayBeSwitched:
    @pytest.mark.parametrize(
        "command",
        [
            "git checkout --detach main",
            "git checkout -q --detach main",
            "git checkout main",
            "git checkout --detach HEAD~0",
        ],
    )
    def test_a_clean_worktree_is_allowed(
        self, handler: DestructiveGitHandler, worktree: Path, command: str
    ) -> None:
        decision, _ = _verdict(handler, command, worktree)
        assert decision == Decision.ALLOW

    def test_a_commit_hash_is_allowed(self, handler: DestructiveGitHandler, worktree: Path) -> None:
        commit = _git(worktree, "rev-parse", "main")
        decision, _ = _verdict(handler, f"git checkout --detach {commit}", worktree)
        assert decision == Decision.ALLOW

    def test_a_dash_c_worktree_is_allowed(
        self, handler: DestructiveGitHandler, worktree: Path, tmp_path: Path
    ) -> None:
        decision, _ = _verdict(handler, f"git -C {worktree} checkout --detach main", tmp_path)
        assert decision == Decision.ALLOW

    def test_an_ignored_file_the_commit_does_not_track_is_allowed(
        self, handler: DestructiveGitHandler, worktree: Path
    ) -> None:
        (worktree / ".git-info-exclude-marker").write_text("x\n")
        exclude = Path(_git(worktree, "rev-parse", "--git-path", "info/exclude"))
        exclude = exclude if exclude.is_absolute() else worktree / exclude
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text(".git-info-exclude-marker\n")
        decision, _ = _verdict(handler, "git checkout --detach main", worktree)
        assert decision == Decision.ALLOW

    def test_an_untracked_file_git_would_keep_is_allowed(
        self, handler: DestructiveGitHandler, worktree: Path
    ) -> None:
        """Git refuses a checkout that would overwrite an untracked file, so none is lost.

        `other.txt` is tracked in no commit, so the switch leaves it alone; it is not
        local work the command discards.
        """
        (worktree / "other.txt").write_text("untracked\n")
        decision, _ = _verdict(handler, "git checkout --detach main", worktree)
        assert decision == Decision.ALLOW

    def test_an_untracked_file_a_commit_would_overwrite_is_denied(
        self, handler: DestructiveGitHandler, worktree: Path
    ) -> None:
        main = worktree.parent / "main"
        (main / "new.txt").write_text("tracked on main\n")
        _git(main, "add", "new.txt")
        _git(main, "commit", "-q", "-m", "new")
        (worktree / "new.txt").write_text("my local work\n")
        _denied(handler, "git checkout --detach main", worktree)


class TestLocalStateStaysDenied:
    def test_a_modified_tracked_file_is_denied(
        self, handler: DestructiveGitHandler, worktree: Path
    ) -> None:
        (worktree / "f.txt").write_text("my unsaved edit\n")
        _denied(handler, "git checkout --detach main", worktree)

    def test_a_staged_change_is_denied(self, handler: DestructiveGitHandler, worktree: Path) -> None:
        (worktree / "f.txt").write_text("my staged edit\n")
        _git(worktree, "add", "f.txt")
        _denied(handler, "git checkout --detach main", worktree)

    @pytest.mark.parametrize("flag", ["-f", "--force"])
    def test_a_forcing_flag_is_denied(
        self, handler: DestructiveGitHandler, worktree: Path, flag: str
    ) -> None:
        decision, _ = _verdict(handler, f"git checkout {flag} --detach main", worktree)
        assert decision == Decision.DENY

    def test_a_named_path_is_denied(self, handler: DestructiveGitHandler, worktree: Path) -> None:
        (worktree / "f.txt").write_text("my unsaved edit\n")
        _denied(handler, "git checkout --detach main -- f.txt", worktree)

    def test_a_commit_the_guard_cannot_read_is_denied(
        self, handler: DestructiveGitHandler, worktree: Path
    ) -> None:
        _denied(handler, "git checkout --detach $(git rev-parse main)", worktree)
