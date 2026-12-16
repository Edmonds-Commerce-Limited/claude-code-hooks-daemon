"""Every "merged into the default" proof reads the live default through ONE shared read.

Real git with a bare origin. The remote-tracking default is as last fetched; here the
remote's default is then REWOUND without a fetch, so the tracking ref still holds the
merged branch while the live default does not. No route may call that branch merged,
and a run asks the remote for the default once, however many branches it judges.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import (
    branch_cleanup,
    branch_delete_decision,
    remote_branch_proof,
)
from claude_code_hooks_daemon.core.branch_approved_delete import (
    ApprovalRefusedError,
    approval_ledger,
    approval_statement,
    delete_approved_unmerged,
    statement_digest,
)
from claude_code_hooks_daemon.core.remote_branch_proof import prove_remote_merged
from claude_code_hooks_daemon.utils import remote_refs
from claude_code_hooks_daemon.utils.git_repo import run_git as real_run_git
from claude_code_hooks_daemon.utils.human_approval import ApprovalCite, VerifiedLine
from tests.support.git_fixtures import git_setup_timeout, run_git

EVENT_ID = "$" + "A" * 43
CITE = ApprovalCite("team-a", EVENT_ID)


def _out(work: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(work), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def _commit_file(work: Path, name: str) -> None:
    (work / f"{name}.txt").write_text(f"{name}\n", encoding="utf-8")
    run_git(work, "add", f"{name}.txt")
    run_git(work, "commit", "-m", name)


def _merge_and_push(work: Path, name: str) -> None:
    """Publish ``name`` off main with one commit, then fast-forward main onto it."""
    run_git(work, "checkout", "-q", "-b", name, "main")
    _commit_file(work, name.replace("/", "-"))
    run_git(work, "push", "-u", "origin", name)
    run_git(work, "checkout", "-q", "main")
    run_git(work, "merge", "--ff-only", name)
    run_git(work, "push", "origin", "main")


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """``release/1``, ``done-a`` and ``done-b`` are merged into ``main`` and fetched.

    Only ``main`` holds the done branches: ``release/1`` is a line older than both.
    """
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    run_git(tmp_path, "init", "--bare", "--initial-branch=main", str(origin))
    run_git(tmp_path, "init", "--initial-branch=main", str(work))
    run_git(work, "config", "user.email", "t@example.invalid")
    run_git(work, "config", "user.name", "Tester")
    run_git(work, "config", "commit.gpgsign", "false")
    run_git(work, "remote", "add", "origin", str(origin))
    run_git(work, "commit", "--allow-empty", "-m", "base")
    run_git(work, "push", "-u", "origin", "main")
    run_git(work, "remote", "set-head", "origin", "main")
    # `release/1` goes first so that it is never a live holder of the done branches.
    for name in ("release/1", "done-a", "done-b"):
        _merge_and_push(work, name)
    run_git(work, "fetch", "origin")
    return work


@pytest.fixture
def rewound(clone: Path) -> Path:
    """Origin's ``main`` goes back to the first commit; ``origin/main`` here is not fetched."""
    origin = Path(_out(clone, "remote", "get-url", "origin"))
    base = _out(clone, "rev-list", "--max-parents=0", "main")
    run_git(origin, "update-ref", "refs/heads/main", base)
    assert _out(clone, "rev-parse", "origin/main") != base
    assert _out(clone, "merge-base", "--is-ancestor", "origin/done-a", "origin/main") == ""
    return clone


@pytest.fixture
def ls_remote_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Every ``git ls-remote`` any module of the proof makes, by its argv after ``ls-remote``."""
    calls: list[tuple[str, ...]] = []

    def counting(directory: Path, *args: str, **kwargs: Any) -> Any:
        if "ls-remote" in args:
            calls.append(tuple(args))
        return real_run_git(directory, *args, **kwargs)

    for module in (branch_delete_decision, remote_branch_proof, remote_refs, branch_cleanup):
        monkeypatch.setattr(module, "run_git", counting)
    return calls


# --- a rewound default never proves a merge ------------------------------------------


def test_the_remote_proof_refuses_a_branch_the_rewound_default_no_longer_holds(
    rewound: Path,
) -> None:
    proof = prove_remote_merged(rewound, "origin", ["done-a"], "main", BranchesConfig())
    assert proof.tips == {}
    assert "done-a" in proof.problems


def test_delete_branch_remote_only_refuses_and_keeps_the_branch(rewound: Path) -> None:
    report = branch_cleanup.delete_remote_branches(rewound, BranchesConfig(), "main", ["done-a"])
    assert report.deleted_remote == ()
    assert "refs/heads/done-a" in _out(rewound, "ls-remote", "--heads", "origin")


def test_cleanup_after_merge_advice_names_no_runnable_remote_delete(rewound: Path) -> None:
    advice = branch_cleanup.remote_delete_advice(rewound, BranchesConfig(), "main", "done-a")
    assert advice is not None
    assert "delete-branch" not in advice.split("is not proven")[0]
    assert "not proven" in advice


def _release_line_post(tip: str) -> VerifiedLine:
    text = approval_statement("origin", "release/1", tip)
    return VerifiedLine(
        "team-a", EVENT_ID, "questions", True, "", 1, body_sha256=statement_digest(text), text=text
    )


def test_the_approved_route_does_not_call_a_line_merged_from_a_stale_default(
    rewound: Path, tmp_path: Path
) -> None:
    tip = _out(rewound, "rev-parse", "origin/release/1")
    with pytest.raises(ApprovalRefusedError, match="release"):
        delete_approved_unmerged(
            rewound,
            BranchesConfig(),
            "main",
            "release/1",
            tip=tip,
            cite=CITE,
            read_line=lambda cite: _release_line_post(tip),
            ledger=approval_ledger(tmp_path / "approvals"),
        )
    assert "refs/heads/release/1" in _out(rewound, "ls-remote", "--heads", "origin")


# --- one live read of the default per run ---------------------------------------------


def test_one_proof_run_reads_the_remote_once_across_several_branches(
    clone: Path, ls_remote_calls: list[tuple[str, ...]]
) -> None:
    proof = prove_remote_merged(
        clone, "origin", ["done-a", "done-b", "no-such"], "main", BranchesConfig()
    )
    assert set(proof.tips) == {"done-a", "done-b"}
    assert len(ls_remote_calls) == 1


def test_delete_branch_remote_only_reads_the_remote_once_for_several_branches(
    clone: Path, ls_remote_calls: list[tuple[str, ...]]
) -> None:
    report = branch_cleanup.delete_remote_branches(
        clone, BranchesConfig(), "main", ["done-a", "done-b"]
    )
    assert set(report.deleted_remote) == {"origin/done-a", "origin/done-b"}
    assert len(ls_remote_calls) == 1


def test_remote_delete_advice_for_several_branches_in_one_run_is_one_read(
    clone: Path, ls_remote_calls: list[tuple[str, ...]]
) -> None:
    with branch_delete_decision.live_read_run():
        for name in ("done-a", "done-b"):
            advice = branch_cleanup.remote_delete_advice(clone, BranchesConfig(), "main", name)
            assert advice is not None
            assert "delete-branch" in advice
    assert len(ls_remote_calls) == 1


def test_a_rewound_default_run_is_also_one_read(
    rewound: Path, ls_remote_calls: list[tuple[str, ...]]
) -> None:
    prove_remote_merged(rewound, "origin", ["done-a", "done-b"], "main", BranchesConfig())
    assert len(ls_remote_calls) == 1


def test_the_approved_route_reads_the_default_through_the_shared_read(
    clone: Path, tmp_path: Path, ls_remote_calls: list[tuple[str, ...]]
) -> None:
    tip = _out(clone, "rev-parse", "origin/release/1")
    run_git(clone, "checkout", "-q", "-b", "later", "main")
    _commit_file(clone, "later")
    run_git(clone, "push", "origin", "later:main")
    run_git(clone, "fetch", "origin")
    delete_approved_unmerged(
        clone,
        BranchesConfig(),
        "main",
        "release/1",
        tip=tip,
        cite=CITE,
        read_line=lambda cite: _release_line_post(tip),
        ledger=approval_ledger(tmp_path / "approvals"),
    )
    reads = [call for call in ls_remote_calls if "push" not in call]
    assert len(reads) == 1


def test_a_run_scope_serves_every_read_from_one_ls_remote(
    clone: Path, ls_remote_calls: list[tuple[str, ...]]
) -> None:
    with branch_delete_decision.live_read_run():
        first = branch_delete_decision.live_heads(clone, "origin")
        second = branch_delete_decision.live_heads(clone, "origin")
        default = branch_delete_decision.live_default_branch(clone, "origin")
    assert first == second
    assert default == "main"
    assert len(ls_remote_calls) == 1


def test_reads_outside_a_run_are_never_cached(
    clone: Path, ls_remote_calls: list[tuple[str, ...]]
) -> None:
    branch_delete_decision.live_heads(clone, "origin")
    branch_delete_decision.live_heads(clone, "origin")
    assert len(ls_remote_calls) == 2


def test_an_unreadable_remote_is_one_failed_read_and_refuses(
    clone: Path, tmp_path: Path, ls_remote_calls: list[tuple[str, ...]]
) -> None:
    run_git(clone, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    proof = prove_remote_merged(clone, "origin", ["done-a", "done-b"], "main", BranchesConfig())
    assert proof.tips == {}
    assert set(proof.problems) == {"done-a", "done-b"}
    assert len(ls_remote_calls) == 1


def test_a_scope_does_not_outlive_its_run(
    clone: Path, ls_remote_calls: list[tuple[str, ...]]
) -> None:
    with branch_delete_decision.live_read_run():
        branch_delete_decision.live_heads(clone, "origin")
    run_git(clone, "push", "origin", "--delete", "done-b")
    heads = branch_delete_decision.live_heads(clone, "origin")
    assert heads is not None
    assert "done-b" not in heads
