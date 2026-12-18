"""secret_file_guard: a ref-only git merge or pull after a move is not a recursive read (#849).

After a computed move (any ``mv``, which may relocate a link) every later ``git``
command was treated as a possible reader, so every directory link became one of
its roots; only ``git status`` and ``git commit`` were trusted. ``git merge`` and
``git pull`` print refs, a diffstat and conflict paths, never file content, so
they are trusted too, with their own option allowlists. An option that runs a
program the guard cannot see (a merge strategy, a strategy option, an
interactive rebase) or a global ``-c`` that may name a merge driver keeps the
command a reader. Plan 00664 phase 2a.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.indexed_project import index_project

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.handlers.pre_tool_use import secret_file_guard as guard_module
from claude_code_hooks_daemon.handlers.pre_tool_use.secret_file_guard import (
    SecretFileGuardHandler,
)
from claude_code_hooks_daemon.utils import protected_file_index, recursive_search

# Assembled so this file never spells a protected name itself.
_P = "id_" + "rsa"
_MOVE = "mv a.txt untracked/scratch/a.txt && "

_TRUSTED = [
    "git merge origin/main",
    "git merge --no-edit origin/main",
    "git merge --ff-only origin/main",
    "git merge --no-ff -m 'merge main' origin/main",
    "git merge --abort",
    "git merge -q --stat origin/main",
    "git pull",
    "git pull --ff-only",
    "git pull --no-rebase origin main",
    "git pull -q origin main",
]

_STILL_READERS = [
    # A strategy runs `git-merge-<name>` from PATH; -X passes it options.
    "git merge -s ours origin/main",
    "git merge --strategy=ours origin/main",
    "git merge -X theirs origin/main",
    "git merge --strategy-option=theirs origin/main",
    "git pull -s recursive origin main",
    "git pull --rebase=interactive",
    # A global -c may name a merge driver; only print-only global options are trusted.
    "git -c merge.x.driver=true merge origin/main",
    # A word bash may expand can become any option.
    "git merge $REF",
    # An option outside the allowlist keeps the command a reader.
    "git merge --unknown-option origin/main",
    # A word after `--` is not trusted to be an operand (security review).
    "git pull -- --upload-pack=x",
    "git merge -- --strategy=ours",
]


class TestFindingTheReads:
    @pytest.mark.parametrize("git", _TRUSTED)
    def test_a_ref_only_merge_or_pull_after_a_move_reads_nothing(self, git: str) -> None:
        assert recursive_search.search_reads(_MOVE + git, "/tmp/proj") == []

    @pytest.mark.parametrize("git", _STILL_READERS)
    def test_a_merge_or_pull_that_may_run_a_program_stays_a_reader(self, git: str) -> None:
        assert recursive_search.search_reads(_MOVE + git, "/tmp/proj") != []

    def test_status_and_commit_stay_trusted(self) -> None:
        assert recursive_search.search_reads(_MOVE + "git status", "/tmp/proj") == []
        assert recursive_search.search_reads(_MOVE + "git commit -m x", "/tmp/proj") == []


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A project where `a.txt` is a link to a directory holding a protected file."""
    root = tmp_path.resolve()
    (root / "untracked" / "scratch").mkdir(parents=True)
    (root / "keys").mkdir()
    (root / "keys" / _P).write_text("not a real key\n")
    (root / "a.txt").symlink_to(root / "keys")
    protected_file_index.reset_index_cache()
    monkeypatch.setattr(guard_module, "resolve_project_root", lambda: str(root))
    index_project(root, SecretFileGuardHandler()._patterns())
    yield root
    protected_file_index.reset_index_cache()


def _decision(command: str, cwd: Path) -> Decision:
    hook_input: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    handler = SecretFileGuardHandler()
    if not handler.matches(hook_input):
        return Decision.ALLOW
    return handler.handle(hook_input).decision


class TestTheVerdict:
    def test_the_reported_merge_after_a_move_is_allowed(self, project: Path) -> None:
        assert _decision(_MOVE + "git merge origin/main", project) == Decision.ALLOW

    def test_a_pull_after_a_move_is_allowed(self, project: Path) -> None:
        assert _decision(_MOVE + "git pull --ff-only", project) == Decision.ALLOW

    def test_a_strategy_merge_after_a_move_is_still_judged_as_a_reader(
        self, project: Path
    ) -> None:
        assert _decision(_MOVE + "git merge -s ours origin/main", project) == Decision.DENY

    def test_reading_the_protected_file_through_the_moved_link_is_still_denied(
        self, project: Path
    ) -> None:
        command = f"{_MOVE}git merge origin/main && cat untracked/scratch/a.txt/{_P}"
        assert _decision(command, project) == Decision.DENY
