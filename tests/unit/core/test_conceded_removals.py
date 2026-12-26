"""#696: a recorded no-value removal is a proof that a worktree's commits hold no value.

The branch-removal ledger records each removal the no-value vote made, with the tip the
vote judged. A worktree's HEAD is covered by such a removal only when every commit in it
was judged: HEAD equals the judged tip or is an ancestor of it. A HEAD with a commit
beyond the judged tip is never covered. A worktree on a branch counts only a removal of
that same branch; a detached worktree counts any removal, by its tip alone.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.conceded_removals import (
    CommittedLedger,
    ConcededRemoval,
    conceded_removal,
    conceded_removal_fn,
)
from claude_code_hooks_daemon.utils.git_repo import run_git

_IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")


def _git(cwd: Path, *argv: str) -> str:
    done = subprocess.run(
        ["git", *_IDENTITY, *argv], cwd=cwd, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _commit(repo: Path, text: str) -> str:
    (repo / "f").write_text(text, encoding="utf-8")
    _git(repo, "commit", "-qam", text)
    return _git(repo, "rev-parse", "HEAD")


def _line(branch: str, tip: str, **extra: object) -> dict[str, object]:
    line: dict[str, object] = {
        "schema": 1,
        "branch": branch,
        "tip": tip,
        "default_sha": "0" * 40,
        "verdict_ids": [f"v-{tip[:8]}"],
        "reviewer_agent_ids": ["a1"],
        "reviewer_models": ["opus"],
        "reply_sha256s": ["0" * 64],
        "reasons": "superseded on main",
        "removed_at": 1.0,
    }
    line.update(extra)
    return line


def _write_ledger(path: Path, *lines: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


@pytest.fixture
def chain(tmp_path: Path) -> tuple[Path, str, str, str]:
    """A repository with commits A <- B <- C on a side line; returns (repo, A, B, C)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "f").write_text("base", encoding="utf-8")
    _git(repo, "add", "f")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "checkout", "-q", "-b", "side")
    first = _commit(repo, "a")
    second = _commit(repo, "b")
    third = _commit(repo, "c")
    _git(repo, "checkout", "-q", "main")
    return repo, first, second, third


class TestTheJudgedTipCoversHead:
    def test_head_equal_to_the_judged_tip_is_covered(
        self, chain: tuple[Path, str, str, str], tmp_path: Path
    ) -> None:
        repo, _a, b, _c = chain
        ledger = tmp_path / "ledger.jsonl"
        _write_ledger(ledger, _line("feat", b))

        found = conceded_removal(repo, b, None, ledger_paths=(ledger,))

        assert found == ConcededRemoval(branch="feat", tip=b)

    def test_head_an_ancestor_of_the_judged_tip_is_covered(
        self, chain: tuple[Path, str, str, str], tmp_path: Path
    ) -> None:
        repo, a, b, _c = chain
        ledger = tmp_path / "ledger.jsonl"
        _write_ledger(ledger, _line("feat", b))

        assert conceded_removal(repo, a, None, ledger_paths=(ledger,)) == ConcededRemoval(
            branch="feat", tip=b
        )

    def test_head_with_a_commit_beyond_the_judged_tip_is_never_covered(
        self, chain: tuple[Path, str, str, str], tmp_path: Path
    ) -> None:
        repo, _a, b, c = chain
        ledger = tmp_path / "ledger.jsonl"
        _write_ledger(ledger, _line("feat", b))

        assert conceded_removal(repo, c, None, ledger_paths=(ledger,)) is None
        assert conceded_removal(repo, c, "feat", ledger_paths=(ledger,)) is None

    def test_a_remote_removal_counts_by_its_tip(
        self, chain: tuple[Path, str, str, str], tmp_path: Path
    ) -> None:
        repo, a, b, _c = chain
        ledger = tmp_path / "ledger.jsonl"
        _write_ledger(ledger, _line("feat", b, remote="origin"))

        assert conceded_removal(repo, a, None, ledger_paths=(ledger,)) is not None


class TestOnlyTheSameBranchCountsForABranchWorktree:
    def test_a_removal_of_the_same_branch_counts(
        self, chain: tuple[Path, str, str, str], tmp_path: Path
    ) -> None:
        repo, _a, b, _c = chain
        ledger = tmp_path / "ledger.jsonl"
        _write_ledger(ledger, _line("feat", b))

        assert conceded_removal(repo, b, "feat", ledger_paths=(ledger,)) is not None

    def test_a_verdict_on_another_branch_never_counts(
        self, chain: tuple[Path, str, str, str], tmp_path: Path
    ) -> None:
        repo, a, b, _c = chain
        ledger = tmp_path / "ledger.jsonl"
        _write_ledger(ledger, _line("other", b))

        assert conceded_removal(repo, b, "feat", ledger_paths=(ledger,)) is None
        assert conceded_removal(repo, a, "feat", ledger_paths=(ledger,)) is None


class TestNothingElseCounts:
    def test_a_removal_git_refused_does_not_count(
        self, chain: tuple[Path, str, str, str], tmp_path: Path
    ) -> None:
        repo, _a, b, _c = chain
        ledger = tmp_path / "ledger.jsonl"
        removal = _line("feat", b)
        refusal = {
            "schema": 1,
            "outcome": "git-refused",
            "branch": "feat",
            "tip": b,
            "verdict_ids": removal["verdict_ids"],
            "detail": "refused",
            "refused_at": 2.0,
        }
        _write_ledger(ledger, removal, refusal)

        assert conceded_removal(repo, b, None, ledger_paths=(ledger,)) is None

    def test_a_missing_ledger_proves_nothing(
        self, chain: tuple[Path, str, str, str], tmp_path: Path
    ) -> None:
        repo, _a, b, _c = chain

        assert conceded_removal(repo, b, None, ledger_paths=(tmp_path / "none.jsonl",)) is None

    def test_a_damaged_ledger_proves_nothing(
        self, chain: tuple[Path, str, str, str], tmp_path: Path
    ) -> None:
        repo, _a, b, _c = chain
        ledger = tmp_path / "ledger.jsonl"
        ledger.write_text("not json\n", encoding="utf-8")

        assert conceded_removal(repo, b, None, ledger_paths=(ledger,)) is None

    def test_a_judged_tip_this_clone_lacks_proves_nothing(
        self, chain: tuple[Path, str, str, str], tmp_path: Path
    ) -> None:
        repo, _a, b, _c = chain
        ledger = tmp_path / "ledger.jsonl"
        _write_ledger(ledger, _line("feat", "f" * 40))

        assert conceded_removal(repo, b, None, ledger_paths=(ledger,)) is None


class TestTheProjectLedger:
    def test_reads_the_main_checkouts_ledger_from_a_linked_worktree(
        self, chain: tuple[Path, str, str, str]
    ) -> None:
        repo, _a, b, _c = chain
        config = BranchesConfig()
        _write_ledger(repo / config.reject.ledger_path, _line("feat", b))
        linked = repo / "untracked" / "worktrees" / "wt"
        _git(repo, "worktree", "add", "-q", "--detach", str(linked), b)

        prove = conceded_removal_fn(linked, config)

        assert prove(b, None) == ConcededRemoval(branch="feat", tip=b)

    def test_a_linked_worktrees_uncommitted_ledger_edit_never_counts(
        self, chain: tuple[Path, str, str, str]
    ) -> None:
        """Review of #930: only the reaped worktree's committed ledger is read."""
        repo, _a, b, _c = chain
        config = BranchesConfig()
        linked = repo / "untracked" / "worktrees" / "wt"
        _git(repo, "worktree", "add", "-q", "-b", "wt", str(linked), "main")
        ledger = linked / config.reject.ledger_path
        _write_ledger(ledger, _line("feat", b))
        prove = conceded_removal_fn(linked, config)

        assert prove(b, None) is None

        _git(linked, "add", "-f", config.reject.ledger_path)
        _git(linked, "commit", "-qm", "ledger")

        assert prove(b, None) == ConcededRemoval(branch="feat", tip=b)

    def test_a_committed_ledger_with_a_dirty_edit_reads_the_committed_lines(
        self, chain: tuple[Path, str, str, str]
    ) -> None:
        repo, a, b, _c = chain
        config = BranchesConfig()
        linked = repo / "untracked" / "worktrees" / "wt"
        _git(repo, "worktree", "add", "-q", "-b", "wt", str(linked), "main")
        ledger = linked / config.reject.ledger_path
        _write_ledger(ledger, _line("feat", a))
        _git(linked, "add", "-f", config.reject.ledger_path)
        _git(linked, "commit", "-qm", "ledger")
        _write_ledger(ledger, _line("feat", a), _line("other", b))
        prove = conceded_removal_fn(linked, config)

        assert prove(b, None) is None
        assert prove(a, None) == ConcededRemoval(branch="feat", tip=a)


class TestOneRun:
    """GitHub #946: a run over many commits reads the ledgers once."""

    @staticmethod
    def _counted(calls: list[str]) -> Any:
        def run(cwd: Path, *argv: str, **options: Any) -> Any:
            calls.append(argv[0])
            return run_git(cwd, *argv, **options)

        return run

    def test_a_tip_this_clone_lacks_costs_no_comparison(
        self, chain: tuple[Path, str, str, str]
    ) -> None:
        repo, a, b, c = chain
        config = BranchesConfig()
        absent = [_line(f"gone-{n}", f"{n:x}" * 40) for n in range(1, 9)]
        _write_ledger(repo / config.reject.ledger_path, *absent, _line("feat", b))
        calls: list[str] = []
        prove = conceded_removal_fn(repo, config, run_fn=self._counted(calls), one_run=True)

        covered = ConcededRemoval(branch="feat", tip=b)
        assert [prove(sha, None) for sha in (a, b, c, a)] == [covered, covered, None, covered]
        assert calls.count("merge-base") == 3
        assert calls.count("rev-list") == 1

    def test_the_ledger_is_read_once(self, chain: tuple[Path, str, str, str]) -> None:
        repo, a, b, _c = chain
        config = BranchesConfig()
        ledger = repo / config.reject.ledger_path
        _write_ledger(ledger, _line("feat", b))
        prove = conceded_removal_fn(repo, config, one_run=True)
        assert prove(b, "feat") is not None
        ledger.unlink()
        assert prove(a, "feat") is not None
        assert prove(a, "other") is None

    def test_no_answer_on_the_tips_compares_them_all(
        self, chain: tuple[Path, str, str, str]
    ) -> None:
        repo, a, b, _c = chain
        config = BranchesConfig()
        _write_ledger(repo / config.reject.ledger_path, _line("feat", b))

        def run(cwd: Path, *argv: str, **options: Any) -> Any:
            broken = argv[0] == "rev-list"
            return run_git(cwd, *argv, *(["--no-such-option"] if broken else []), **options)

        prove = conceded_removal_fn(repo, config, run_fn=run, one_run=True)
        assert prove(a, None) == ConcededRemoval(branch="feat", tip=b)

    def test_a_damaged_ledger_proves_nothing(self, chain: tuple[Path, str, str, str]) -> None:
        repo, _a, b, _c = chain
        config = BranchesConfig()
        ledger = repo / config.reject.ledger_path
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text("not json\n", encoding="utf-8")
        assert conceded_removal_fn(repo, config, one_run=True)(b, None) is None


def test_a_committed_ledger_in_a_folder_is_read_from_that_folder(
    chain: tuple[Path, str, str, str],
) -> None:
    repo, _first, judged, _beyond = chain
    project = repo / "project"
    _write_ledger(project / "removals.jsonl", _line("side", judged))
    _git(repo, "add", "project")
    _git(repo, "commit", "-qm", "ledger")

    found = conceded_removal(
        project,
        judged,
        "side",
        ledger_paths=(),
        committed=(CommittedLedger(project, "removals.jsonl"),),
    )

    assert found == ConcededRemoval(branch="side", tip=judged)
