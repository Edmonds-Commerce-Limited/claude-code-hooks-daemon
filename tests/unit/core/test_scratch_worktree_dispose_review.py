"""Review findings on the worktree scratch disposal (GitHub #874, #596).

Four things a reviewer reproduced: a credentials-looking NAME deleted real work unread, an
object store holding commits nothing names any more was released, ``--worktree`` ignored the
caller's own and any live session, and the plain ``git worktree remove`` was never put to the
destructive_git handler. Real git projects; deletions only in tmp fixtures.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.scratch_session import ensure_session_dir
from claude_code_hooks_daemon.core.scratch_worktree_dispose import (
    DisposeResult,
    dispose_worktree_scratch,
)
from tests.support.scratch_tree import GitProject, build_git_project, commit_file, git
from tests.unit.core.test_scratch_worktree_dispose import guard_decision

_SESSION_ID = "aaaaaaaa11112222"
_ELSEWHERE = {1: Path("/elsewhere")}


@pytest.fixture
def gp(tmp_path: Path) -> GitProject:
    gp = build_git_project(tmp_path)
    (gp.project / ".claude" / "hooks-daemon").mkdir(parents=True)
    return gp


@pytest.fixture
def worktree(gp: GitProject) -> Path:
    path = gp.tree.base / "wt-done"
    git(gp.project, "worktree", "add", "-q", "-b", "topic", str(path))
    return path


def _session(worktree: Path) -> Path:
    return ensure_session_dir(
        worktree / "untracked" / "scratch",
        _SESSION_ID,
        now=datetime(2026, 12, 1, tzinfo=UTC),
        checkout=str(worktree),
        branch="topic",
    ).path


def _dispose(
    gp: GitProject,
    worktree: Path,
    *,
    cwds: dict[int, Path] | None = None,
    own_session: str | None = None,
) -> DisposeResult:
    if own_session is None:
        return dispose_worktree_scratch(
            gp.project, worktree, process_cwds=lambda: cwds or _ELSEWHERE
        )
    return dispose_worktree_scratch(
        gp.project,
        worktree,
        process_cwds=lambda: cwds or _ELSEWHERE,
        own_session=own_session,
    )


def _text(result: DisposeResult) -> str:
    return "\n".join(f"{line.entry}: {line.text}" for line in result.lines)


class TestACredentialsLookingNameNeverCarriesWork:
    def test_a_draft_with_a_module_named_credentials_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        draft = _session(worktree) / "draft-auth-rewrite"
        (draft / "src").mkdir(parents=True)
        (draft / "DESIGN-NOTES.md").write_text("two days of unique design notes\n")
        (draft / "src" / "credentials.py").write_text("def load(): ...\n")
        result = _dispose(gp, worktree)
        assert (draft / "DESIGN-NOTES.md").exists()
        assert result.refused
        assert "draft-auth-rewrite" in _text(result)

    def test_a_lexer_draft_with_a_tokens_folder_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        draft = _session(worktree) / "lexer-spike"
        (draft / "tokens").mkdir(parents=True)
        (draft / "tokens" / "keywords.txt").write_text("unique work\n")
        (draft / "parser.py").write_text("unique work\n")
        _dispose(gp, worktree)
        assert (draft / "parser.py").exists()
        assert (draft / "tokens" / "keywords.txt").exists()

    def test_a_spent_run_whose_only_odd_part_is_a_credential_store_folder_goes(
        self, gp: GitProject, worktree: Path
    ) -> None:
        run = _session(worktree) / "server-run"
        store = run / ".aws"
        store.mkdir(parents=True)
        (store / "config").write_text("TOPSEKRIT-value\n")
        (run / "server.log").write_text("noise\n")
        result = _dispose(gp, worktree)
        assert not run.exists()
        assert not result.refused
        assert "TOPSEKRIT" not in _text(result)
        assert "config" not in _text(result)

    def test_unproved_work_beside_a_credential_store_keeps_the_whole_entry(
        self, gp: GitProject, worktree: Path
    ) -> None:
        run = _session(worktree) / "server-run"
        (run / ".ssh").mkdir(parents=True)
        (run / ".ssh" / "known_hosts").write_text("host\n")
        (run / "DESIGN-NOTES.md").write_text("unique notes\n")
        result = _dispose(gp, worktree)
        assert (run / "DESIGN-NOTES.md").exists()
        assert (run / ".ssh" / "known_hosts").exists()
        text = _text(result)
        assert "server-run" in text
        assert "known_hosts" not in text

    def test_a_source_folder_called_tokens_or_a_dotenv_file_is_not_a_credential_store(
        self, gp: GitProject, worktree: Path
    ) -> None:
        run = _session(worktree) / "spike"
        (run / "tokens").mkdir(parents=True)
        (run / "tokens" / "a.py").write_text("x = 1\n")
        _dispose(gp, worktree)
        assert (run / "tokens" / "a.py").exists()


class TestAnObjectStoreWithUnreachableObjectsIsKept:
    def _nest(self, worktree: Path, name: str) -> Path:
        path = _session(worktree) / name
        path.mkdir(parents=True)
        return path

    def test_a_standalone_repository_with_an_orphaned_commit_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        nested = self._nest(worktree, "fixture")
        git(nested, "init", "-q", "-b", "main")
        commit_file(nested, "notes.txt", "mine only\n")
        git(nested, "checkout", "-q", "--orphan", "empty")
        git(nested, "rm", "-q", "-rf", "--cached", ".")
        (nested / "notes.txt").unlink()
        git(nested, "branch", "-D", "main")
        git(nested, "reflog", "expire", "--expire=now", "--all")
        result = _dispose(gp, worktree)
        assert (nested / ".git").exists()
        assert result.refused
        assert "unreachable" in _text(result)

    def test_a_clone_of_the_project_with_a_dropped_stash_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        nested = self._nest(worktree, "clone")
        git(gp.tree.base, "clone", "-q", f"file://{gp.remote}", str(nested))
        (nested / "wip.txt").write_text("work that only the stash held\n")
        git(nested, "add", "wip.txt")
        git(nested, "stash")
        git(nested, "stash", "drop")
        result = _dispose(gp, worktree)
        assert (nested / ".git").exists()
        assert result.refused

    def test_a_clean_clone_of_the_project_still_goes(self, gp: GitProject, worktree: Path) -> None:
        nested = self._nest(worktree, "clone")
        git(gp.tree.base, "clone", "-q", f"file://{gp.remote}", str(nested))
        result = _dispose(gp, worktree)
        assert not nested.exists()
        assert not result.refused


class TestLiveAndOwnSessionsAreKept:
    def test_the_callers_own_session_directory_is_left_alone(
        self, gp: GitProject, worktree: Path
    ) -> None:
        session = _session(worktree)
        (session / "noise").mkdir()
        (session / "noise" / "run.log").write_text("noise\n")
        result = _dispose(gp, worktree, own_session=_SESSION_ID)
        assert (session / "noise" / "run.log").exists()
        assert session.exists()
        assert result.refused

    def test_an_entry_beside_one_a_live_process_is_in_is_kept(
        self, gp: GitProject, worktree: Path
    ) -> None:
        session = _session(worktree)
        (session / "busy").mkdir()
        (session / "noise").mkdir()
        (session / "noise" / "run.log").write_text("noise\n")
        result = _dispose(gp, worktree, cwds={1: session / "busy"})
        assert (session / "noise" / "run.log").exists()
        assert (session / "busy").exists()
        assert result.refused

    def test_a_process_working_inside_the_worktree_means_it_is_not_finished(
        self, gp: GitProject, worktree: Path
    ) -> None:
        session = _session(worktree)
        (session / "noise").mkdir()
        (session / "noise" / "run.log").write_text("noise\n")
        result = _dispose(gp, worktree, cwds={1: worktree / "src"})
        assert (session / "noise" / "run.log").exists()
        assert result.refused
        assert "working directory" in _text(result)


class TestTheDestructiveGitHandlerJudgesThePlainRemove:
    def test_the_remove_is_denied_while_work_is_kept_and_allowed_once_it_is_gone(
        self, gp: GitProject, worktree: Path
    ) -> None:
        session = _session(worktree)
        (session / "draft").mkdir()
        (session / "draft" / "DESIGN-NOTES.md").write_text("unique notes\n")
        command = f"git worktree remove {worktree}"
        assert guard_decision(gp.project, command) != Decision.ALLOW
        (session / "draft" / "DESIGN-NOTES.md").unlink()
        (session / "draft").rmdir()
        _dispose(gp, worktree)
        assert guard_decision(gp.project, command) == Decision.ALLOW
