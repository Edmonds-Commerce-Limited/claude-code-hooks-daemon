"""`git checkout --ours|--theirs <path>` on an untouched conflicted file is allowed.

During a merge, cherry-pick, revert or rebase, taking one side of a conflicted file
discards only the conflict text git itself wrote. The allowance holds only when the
worktree file is byte-for-byte what git's own three-way merge of the index stages
produces, so nothing hand-edited can be lost. Every other shape still denies.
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
_BASE = "line one\nline two\nline three\n"


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *_GIT_IDENTITY, *args], cwd=cwd, capture_output=True, text=True, check=check
    )


def _commit(repo: Path, name: str, text: str, message: str) -> None:
    (repo / name).write_text(text)
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """`main` and `other` both rewrite `plan.md` line two, so a merge conflicts."""
    repo = tmp_path / "repo"
    _git(tmp_path, "init", "-q", "-b", "main", str(repo))
    _commit(repo, "plan.md", _BASE, "base")
    _commit(repo, "keep.md", "kept\n", "keep")
    _git(repo, "checkout", "-q", "-b", "other")
    _commit(repo, "plan.md", "line one\nOTHER two\nline three\n", "other")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "plan.md", "line one\nMAIN two\nline three\n", "main")
    return repo


@pytest.fixture
def handler() -> DestructiveGitHandler:
    return DestructiveGitHandler()


def _verdict(handler: DestructiveGitHandler, command: str, cwd: Path) -> tuple[Decision, str]:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    assert handler.matches(hook_input) is True
    result = handler.handle(hook_input)
    return result.decision, result.rule or ""


def _denied(handler: DestructiveGitHandler, command: str, cwd: Path) -> None:
    assert _verdict(handler, command, cwd) == (Decision.DENY, RuleID.GIT_CHECKOUT_DISCARD)


def _conflicted_merge(repo: Path) -> None:
    assert _git(repo, "merge", "other", check=False).returncode != 0


class TestAnUntouchedConflictIsAllowed:
    def test_theirs_on_an_untouched_conflicted_file_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _conflicted_merge(repo)
        decision, _ = _verdict(handler, "git checkout --theirs plan.md", repo)
        assert decision == Decision.ALLOW

    def test_ours_on_an_untouched_conflicted_file_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _conflicted_merge(repo)
        decision, _ = _verdict(handler, "git checkout --ours -- plan.md", repo)
        assert decision == Decision.ALLOW

    def test_the_allowed_command_takes_the_side(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _conflicted_merge(repo)
        decision, _ = _verdict(handler, "git checkout --theirs -- plan.md", repo)
        assert decision == Decision.ALLOW
        _git(repo, "checkout", "--theirs", "--", "plan.md")
        assert (repo / "plan.md").read_text() == "line one\nOTHER two\nline three\n"

    def test_a_cherry_pick_conflict_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        assert _git(repo, "cherry-pick", "other", check=False).returncode != 0
        decision, _ = _verdict(handler, "git checkout --theirs plan.md", repo)
        assert decision == Decision.ALLOW

    def test_a_diff3_conflict_is_allowed(self, handler: DestructiveGitHandler, repo: Path) -> None:
        _git(repo, "config", "merge.conflictStyle", "diff3")
        _conflicted_merge(repo)
        decision, _ = _verdict(handler, "git checkout --theirs plan.md", repo)
        assert decision == Decision.ALLOW


def _first_marker_note(repo: Path, marker: str, note: str) -> None:
    """Append ``note`` to the first line of ``plan.md`` that starts with ``marker``."""
    lines = (repo / "plan.md").read_text().split("\n")
    index = next(i for i, line in enumerate(lines) if line.startswith(marker))
    lines[index] += note
    (repo / "plan.md").write_text("\n".join(lines))


class TestLabelsComeFromGitNotTheFile:
    @pytest.mark.parametrize("marker", ["<<<<<<< ", ">>>>>>> "])
    def test_a_note_appended_to_a_merge_marker_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, marker: str
    ) -> None:
        _conflicted_merge(repo)
        _first_marker_note(repo, marker, " keep M: bug 123")
        _denied(handler, "git checkout --ours plan.md", repo)

    def test_a_note_appended_to_a_base_marker_is_denied(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _git(repo, "config", "merge.conflictStyle", "diff3")
        _conflicted_merge(repo)
        _first_marker_note(repo, "||||||| ", " keep M: bug 123")
        _denied(handler, "git checkout --ours plan.md", repo)

    @pytest.mark.parametrize("operation", ["cherry-pick", "revert"])
    def test_a_note_appended_to_a_pick_marker_is_denied(
        self, handler: DestructiveGitHandler, repo: Path, operation: str
    ) -> None:
        assert _git(repo, operation, "other", check=False).returncode != 0
        _first_marker_note(repo, ">>>>>>> ", " keep M: bug 123")
        _denied(handler, "git checkout --ours plan.md", repo)

    @pytest.mark.parametrize("style", ["merge", "diff3", "zdiff3"])
    @pytest.mark.parametrize("operation", ["cherry-pick", "revert"])
    def test_a_pick_or_revert_conflict_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, operation: str, style: str
    ) -> None:
        _git(repo, "config", "merge.conflictStyle", style)
        assert _git(repo, operation, "other", check=False).returncode != 0
        decision, _ = _verdict(handler, "git checkout --theirs plan.md", repo)
        assert decision == Decision.ALLOW

    @pytest.mark.parametrize("style", ["merge", "diff3", "zdiff3"])
    def test_a_merge_conflict_is_allowed_in_every_style(
        self, handler: DestructiveGitHandler, repo: Path, style: str
    ) -> None:
        _git(repo, "config", "merge.conflictStyle", style)
        _conflicted_merge(repo)
        decision, _ = _verdict(handler, "git checkout --ours plan.md", repo)
        assert decision == Decision.ALLOW

    def test_a_remote_tracking_merge_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _git(repo, "update-ref", "refs/remotes/origin/other", "other")
        assert _git(repo, "merge", "origin/other", check=False).returncode != 0
        decision, _ = _verdict(handler, "git checkout --ours plan.md", repo)
        assert decision == Decision.ALLOW

    @pytest.mark.parametrize("style", ["merge", "diff3"])
    def test_a_rebase_conflict_is_allowed(
        self, handler: DestructiveGitHandler, repo: Path, style: str
    ) -> None:
        _git(repo, "config", "merge.conflictStyle", style)
        assert _git(repo, "rebase", "other", check=False).returncode != 0
        decision, _ = _verdict(handler, "git checkout --theirs plan.md", repo)
        assert decision == Decision.ALLOW

    def test_a_note_appended_in_a_rebase_is_denied(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        assert _git(repo, "rebase", "other", check=False).returncode != 0
        _first_marker_note(repo, "<<<<<<< ", " keep M: bug 123")
        _denied(handler, "git checkout --theirs plan.md", repo)

    def test_a_merge_with_a_custom_message_is_refused(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        assert _git(repo, "merge", "-m", "custom words", "other", check=False).returncode != 0
        _denied(handler, "git checkout --ours plan.md", repo)

    def test_a_merge_by_commit_id_is_refused(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        other = _git(repo, "rev-parse", "other").stdout.strip()
        assert _git(repo, "merge", other, check=False).returncode != 0
        _denied(handler, "git checkout --ours plan.md", repo)

    def test_an_unreadable_conflict_style_is_refused(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _conflicted_merge(repo)
        _git(repo, "config", "merge.conflictStyle", "nonsense")
        _denied(handler, "git checkout --ours plan.md", repo)


class TestConversionSettings:
    def test_autocrlf_input_does_not_refuse(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        # `input` converts on add only, never on checkout. The host's own global git
        # configuration is deliberately left in play.
        _git(repo, "config", "core.autocrlf", "input")
        _conflicted_merge(repo)
        decision, _ = _verdict(handler, "git checkout --theirs plan.md", repo)
        assert decision == Decision.ALLOW

    @pytest.mark.parametrize("setting", ["true", "TRUE"])
    def test_autocrlf_true_is_refused(
        self, handler: DestructiveGitHandler, repo: Path, setting: str
    ) -> None:
        _git(repo, "config", "core.autocrlf", setting)
        _conflicted_merge(repo)
        _denied(handler, "git checkout --theirs plan.md", repo)


class TestAnythingElseStaysDenied:
    def test_a_hand_edited_conflicted_file_is_denied(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _conflicted_merge(repo)
        with (repo / "plan.md").open("a") as handle:
            handle.write("my careful resolution notes\n")
        _denied(handler, "git checkout --theirs plan.md", repo)

    def test_a_resolved_by_hand_file_is_denied(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _conflicted_merge(repo)
        (repo / "plan.md").write_text("line one\nmy merged two\nline three\n")
        _denied(handler, "git checkout --ours plan.md", repo)

    def test_no_operation_in_progress_is_denied(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _denied(handler, "git checkout --theirs plan.md", repo)

    def test_a_merged_path_during_a_merge_is_denied(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _conflicted_merge(repo)
        (repo / "keep.md").write_text("my edit\n")
        _denied(handler, "git checkout --theirs keep.md", repo)

    def test_one_unmerged_and_one_merged_path_is_denied(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _conflicted_merge(repo)
        _denied(handler, "git checkout --theirs plan.md keep.md", repo)

    def test_a_directory_operand_is_denied(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _conflicted_merge(repo)
        _denied(handler, "git checkout --theirs .", repo)

    def test_a_glob_operand_is_denied(self, handler: DestructiveGitHandler, repo: Path) -> None:
        _conflicted_merge(repo)
        _denied(handler, "git checkout --theirs '*.md'", repo)

    def test_a_commit_before_the_paths_is_denied(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _conflicted_merge(repo)
        _denied(handler, "git checkout --theirs other -- plan.md", repo)

    def test_a_merge_attribute_is_denied(self, handler: DestructiveGitHandler, repo: Path) -> None:
        (repo / ".git" / "info").mkdir(exist_ok=True)
        (repo / ".git" / "info" / "attributes").write_text("plan.md merge=binary\n")
        _conflicted_merge(repo)
        _denied(handler, "git checkout --theirs plan.md", repo)

    def test_a_modify_delete_conflict_is_denied(
        self, handler: DestructiveGitHandler, repo: Path
    ) -> None:
        _git(repo, "checkout", "-q", "-b", "deleter", "main~1")
        _git(repo, "rm", "-q", "plan.md")
        _git(repo, "commit", "-q", "-m", "delete")
        _git(repo, "checkout", "-q", "main")
        assert _git(repo, "merge", "deleter", check=False).returncode != 0
        _denied(handler, "git checkout --theirs plan.md", repo)
        _denied(handler, "git checkout --ours plan.md", repo)

    def test_a_chained_command_is_denied(self, handler: DestructiveGitHandler, repo: Path) -> None:
        _conflicted_merge(repo)
        decision, _ = _verdict(handler, "git checkout --theirs plan.md && touch x", repo)
        assert decision == Decision.DENY
