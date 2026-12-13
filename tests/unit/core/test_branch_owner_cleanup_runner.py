"""A1 end to end: the handler records the merge, the hygiene runner cleans it (Plan 00665).

No human step: the merge hook writes one small record, and the session's next background
hygiene run removes the merged branch, its remote copy and its clean worktree without the
periodic sweep's one-hour grace. Entries another session wrote, stale entries, and every
branch the proof, the liveness check or the clean check refuses are never honoured as owned.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_handover import HandoverRemoval
from claude_code_hooks_daemon.core.branch_hygiene_runner import (
    HygieneRunner,
    run_owner_cleanup,
    settled_names,
    sweep_handed_over,
)
from claude_code_hooks_daemon.core.owner_merge_record import (
    MAX_AGE_SECONDS,
    OwnedMerge,
    read_owned,
    record_merges,
)
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.handlers.post_tool_use.cleanup_after_merge import (
    CleanupAfterMergeHandler,
)

_CONFIG = BranchesConfig.model_validate({"default": "main", "cleanup_after_merge": {"mode": "act"}})
SESSION = "sess-1"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _idle(_branch: str, _worktree: Path | None) -> str | None:
    return None


def _no_prs(_repo: Path) -> frozenset[str]:
    return frozenset()


def _inline(job: Callable[[], None]) -> None:
    job()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _runner(*, owner_live: Callable[[str, Path | None], str | None] = _idle) -> HygieneRunner:
    return HygieneRunner(
        sweep=lambda r, c: sweep_handed_over(r, c, _no_prs, live_check=owner_live),
        owner=partial(run_owner_cleanup, pr_lookup=_no_prs, live_check=owner_live),
        start=_inline,
        clock=lambda: 0.0,
    )


def _worktree(repo: Path, tmp_path: Path, name: str) -> Path:
    where = tmp_path / f"wt-{name}"
    _git(repo, "worktree", "add", "-q", "-b", name, str(where), "main")
    (where / f"{name}.txt").write_text(name, encoding="utf-8")
    _git(where, "add", f"{name}.txt")
    _git(where, "commit", "-q", "-m", name)
    _git(where, "push", "-q", "origin", name)
    return where


def _merge_via_handler(repo: Path, name: str, session: str = SESSION) -> None:
    """A real merge, pushed, then the post-merge hook for it."""
    _git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
    _git(repo, "push", "-q", "origin", "main")
    handler = CleanupAfterMergeHandler()
    handler._branches = _CONFIG
    data: dict[str, Any] = {
        "tool_name": "Bash",
        "tool_input": {"command": f"git merge --no-ff {name}"},
        "cwd": str(repo),
        "session_id": session,
    }
    handler.handle(data)


def _refs(repo: Path) -> set[str]:
    return set(_git(repo, "for-each-ref", "--format=%(refname)").splitlines())


def _owned(repo: Path) -> list[str]:
    return [m.name for m in read_owned(get_untracked_dir(repo), SESSION, now=time.time())]


def test_the_merge_then_the_next_run_leaves_nothing_behind(repo: Path, tmp_path: Path) -> None:
    where = _worktree(repo, tmp_path, "feat")
    _merge_via_handler(repo, "feat")
    before = _refs(repo)

    runner = _runner()
    runner.kick(repo, _CONFIG, SESSION)

    assert not where.exists()
    assert "feat" not in _git(repo, "worktree", "list", "--porcelain")
    assert "refs/heads/feat" not in _refs(repo)
    assert _git(repo, "ls-remote", "--heads", "origin", "feat") == ""
    assert _refs(repo) <= before
    assert _owned(repo) == []
    assert runner.take_report(repo) is not None


def test_an_entry_another_session_wrote_keeps_the_grace(repo: Path, tmp_path: Path) -> None:
    where = _worktree(repo, tmp_path, "feat")
    _merge_via_handler(repo, "feat", session="sess-2")

    _runner().kick(repo, _CONFIG, SESSION)

    assert where.exists()
    assert "refs/heads/feat" in _refs(repo)


def test_a_stale_entry_is_ignored(repo: Path, tmp_path: Path) -> None:
    where = _worktree(repo, tmp_path, "feat")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    _git(repo, "push", "-q", "origin", "main")
    old = time.time() - MAX_AGE_SECONDS - 60
    record_merges(
        get_untracked_dir(repo),
        SESSION,
        [OwnedMerge("feat", "main", _git(repo, "rev-parse", "feat"), SESSION, old)],
    )

    _runner().kick(repo, _CONFIG, SESSION)

    assert where.exists()
    assert "refs/heads/feat" in _refs(repo)


def test_a_session_with_no_record_runs_no_owner_cleanup(repo: Path, tmp_path: Path) -> None:
    where = _worktree(repo, tmp_path, "feat")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    _git(repo, "push", "-q", "origin", "main")
    _runner().kick(repo, _CONFIG, SESSION)
    _runner().kick(repo, _CONFIG, None)
    assert where.exists()


def test_a_dirty_worktree_is_kept_and_its_entry_dropped(repo: Path, tmp_path: Path) -> None:
    where = _worktree(repo, tmp_path, "feat")
    _merge_via_handler(repo, "feat")
    (where / "dirty.txt").write_text("work", encoding="utf-8")

    _runner().kick(repo, _CONFIG, SESSION)

    assert (where / "dirty.txt").exists()
    assert "refs/heads/feat" in _refs(repo)
    assert _owned(repo) == []


def test_a_live_branch_is_kept_whole_and_its_entry_dropped(repo: Path, tmp_path: Path) -> None:
    where = _worktree(repo, tmp_path, "feat")
    _merge_via_handler(repo, "feat")

    _runner(owner_live=lambda _b, _w: "an agent is working in it").kick(repo, _CONFIG, SESSION)

    assert where.exists()
    assert _git(repo, "ls-remote", "--heads", "origin", "feat") != ""
    assert _owned(repo) == []


def test_a_branch_that_moved_since_the_merge_is_kept_and_its_entry_dropped(
    repo: Path, tmp_path: Path
) -> None:
    where = _worktree(repo, tmp_path, "feat")
    _merge_via_handler(repo, "feat")
    _git(where, "commit", "-q", "--allow-empty", "-m", "new work after the merge")

    _runner().kick(repo, _CONFIG, SESSION)

    assert where.exists()
    assert "refs/heads/feat" in _refs(repo)
    assert _owned(repo) == []


def test_an_entry_not_yet_provable_waits_for_a_later_run(repo: Path, tmp_path: Path) -> None:
    """Merged locally but not yet pushed: no holder on the remote, so nothing goes and it stays."""
    where = _worktree(repo, tmp_path, "feat")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    handler = CleanupAfterMergeHandler()
    handler._branches = _CONFIG
    handler.handle(
        {
            "tool_name": "Bash",
            "tool_input": {"command": "git merge --no-ff feat"},
            "cwd": str(repo),
            "session_id": SESSION,
        }
    )

    _runner().kick(repo, _CONFIG, SESSION)
    assert where.exists()
    assert _owned(repo) == ["feat"]

    _git(repo, "push", "-q", "origin", "main")
    _runner().kick(repo, _CONFIG, SESSION)
    assert not where.exists()
    assert _owned(repo) == []


def test_the_default_owner_step_is_silent_without_a_record(tmp_path: Path) -> None:
    assert run_owner_cleanup(tmp_path, _CONFIG, SESSION) == HandoverRemoval()


def test_a_merge_made_inside_a_linked_worktree_is_still_cleaned(repo: Path, tmp_path: Path) -> None:
    """The record goes under the MAIN checkout, where the runner looks."""
    feat = _worktree(repo, tmp_path, "feat")
    _git(repo, "checkout", "-q", "-b", "parked")
    seat = tmp_path / "seat"
    _git(repo, "worktree", "add", "-q", str(seat), "main")
    _git(seat, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    _git(seat, "push", "-q", "origin", "main")
    handler = CleanupAfterMergeHandler()
    handler._branches = _CONFIG
    handler.handle(
        {
            "tool_name": "Bash",
            "tool_input": {"command": "git merge --no-ff feat"},
            "cwd": str(seat),
            "session_id": SESSION,
        }
    )
    assert _owned(repo) == ["feat"]

    _runner().kick(repo, _CONFIG, SESSION)

    assert not feat.exists()
    assert "refs/heads/feat" not in _refs(repo)
    assert _git(repo, "ls-remote", "--heads", "origin", "feat") == ""
    assert _owned(repo) == []


def test_a_differently_named_remote_settles_the_entry(repo: Path, tmp_path: Path) -> None:
    _git(repo, "worktree", "remove", "--force", str(_worktree(repo, tmp_path, "feat")))
    _git(repo, "remote", "rename", "origin", "up")
    config = BranchesConfig.model_validate(
        {"default": "main", "remote": "up", "cleanup_after_merge": {"mode": "act"}}
    )
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    _git(repo, "push", "-q", "up", "main")
    record_merges(
        get_untracked_dir(repo),
        SESSION,
        [OwnedMerge("feat", "main", _git(repo, "rev-parse", "feat"), SESSION, time.time())],
    )
    _git(repo, "branch", "-q", "-D", "feat")

    removal = run_owner_cleanup(repo, config, SESSION, pr_lookup=_no_prs, live_check=_idle)

    assert removal.remote == ("up/feat",)
    assert _owned(repo) == []


def test_an_entry_whose_branch_is_gone_everywhere_settles(repo: Path) -> None:
    record_merges(
        get_untracked_dir(repo),
        SESSION,
        [OwnedMerge("ghost", "main", "a" * 40, SESSION, time.time())],
    )
    calls: list[Path] = []

    def lookup(path: Path) -> frozenset[str]:
        calls.append(path)
        return frozenset()

    run_owner_cleanup(repo, _CONFIG, SESSION, pr_lookup=lookup, live_check=_idle)
    assert _owned(repo) == []
    assert calls == []


def test_the_word_grace_in_another_reason_still_settles_the_entry() -> None:
    reason = HandoverRemoval(
        kept=("feat: the worktree has a note about the grace period",), judged=("feat",)
    )
    assert settled_names(reason, ["feat"]) == {"feat"}
    graced = HandoverRemoval(kept=("feat: anything",), judged=("feat",), grace_kept=("feat",))
    assert settled_names(graced, ["feat"]) == set()


def test_the_periodic_sweep_reports_the_grace_by_name(repo: Path, tmp_path: Path) -> None:
    _worktree(repo, tmp_path, "feat")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge feat", "feat")
    _git(repo, "push", "-q", "origin", "main")
    removal = sweep_handed_over(repo, _CONFIG, _no_prs, live_check=_idle)
    assert removal.grace_kept == ("feat",)
