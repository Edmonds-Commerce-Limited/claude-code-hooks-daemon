"""Merged means ancestry of the live default only: no route treats a squash as done (C2-2).

A squash-merged branch and a park-carried branch are not ancestors of the default. They
stay open in the count, survive ``branch-sweep --clean``, and no printed advice (the
sweep report, the stop guard's fix line) offers a command the delete decision refuses.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_cleanup, branch_inventory, branch_sweep
from claude_code_hooks_daemon.core.branch_inventory import BranchState, Pool, build_inventory
from claude_code_hooks_daemon.core.branch_records import TOUCHED_KEY
from claude_code_hooks_daemon.core.branch_stop_guard import judge_stop

SESSION = "sess-1"
_ENV = {
    "GIT_AUTHOR_NAME": "Test Author",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test Author",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "PATH": "/usr/bin:/bin",
}
_CONFIG = BranchesConfig(default="main")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**_ENV, "HOME": str(repo)},
    ).stdout


def _commit(repo: Path, filename: str) -> None:
    (repo / filename).write_text(f"{filename}\n", encoding="utf-8")
    _git(repo, "add", filename)
    _git(repo, "commit", "-q", "-m", f"Add {filename}")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "--quiet", "--bare", "-b", "main", str(bare))
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "test@example.com")
    (path / ".git" / "info" / "exclude").write_text("untracked/\n", encoding="utf-8")
    _commit(path, "base.txt")
    _git(path, "remote", "add", "origin", str(bare))
    _git(path, "push", "--quiet", "origin", "main")
    _git(path, "remote", "set-head", "origin", "main")
    return path


def _squash_merge(repo: Path, name: str) -> None:
    _git(repo, "checkout", "-q", "-b", name)
    _commit(repo, f"{name}.txt")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "--squash", name)
    _git(repo, "commit", "-q", "-m", f"Squash {name}")
    _git(repo, "push", "--quiet", "origin", "main")
    _git(repo, "config", "--add", f"branch.{name}.{TOUCHED_KEY}", f"{SESSION}:")


def _park_carried(repo: Path, name: str) -> None:
    _git(repo, "checkout", "-q", "-b", name)
    _commit(repo, f"{name}.txt")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--ff-only", name)
    _git(repo, "push", "--quiet", "origin", "main")
    _git(repo, "checkout", "-q", name)
    _git(
        repo,
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "Park branch: waiting on review",
        "-m",
        "Parked-Reason: waiting on review\nParked-By: t",
    )
    _git(repo, "checkout", "-q", "main")


def _branches(repo: Path) -> set[str]:
    return set(_git(repo, "branch", "--format=%(refname:short)").split())


class TestSquashMergedBranchStaysOpen:
    def test_it_counts_as_open_work(self, repo: Path) -> None:
        _squash_merge(repo, "squashed")
        record = build_inventory(repo, _CONFIG).records["squashed"]
        assert branch_inventory.pool_of(record.state) == Pool.OPEN

    def test_clean_sweep_never_deletes_it(self, repo: Path) -> None:
        _squash_merge(repo, "squashed")
        branch_cleanup.clean_sweep(repo, _CONFIG, dry_run=False)
        assert "squashed" in _branches(repo)

    def test_clean_sweep_is_not_given_content_proof(self, repo: Path) -> None:
        _squash_merge(repo, "squashed")
        report = branch_cleanup.clean_sweep(repo, _CONFIG, dry_run=True)
        assert "delete-branch squashed" not in "\n".join(branch_cleanup.render(report))

    def test_the_stop_guard_never_offers_its_removal(self, repo: Path) -> None:
        _squash_merge(repo, "squashed")
        judgement = judge_stop(
            repo,
            build_inventory(repo, _CONFIG),
            _CONFIG,
            session_id=SESSION,
            agent_id=None,
        )
        commands = [c for f in judgement.findings for c in f.commands]
        assert not any("squashed" in c and ("delete" in c or "--clean" in c) for c in commands)


class TestParkCarriedBranchIsOpenWork:
    def test_it_counts_in_the_open_pool(self, repo: Path) -> None:
        _park_carried(repo, "carried")
        inventory = build_inventory(repo, _CONFIG)
        assert branch_inventory.pool_of(inventory.records["carried"].state) == Pool.OPEN
        assert branch_sweep.pool_count(inventory, Pool.OPEN) == 1

    def test_the_shared_ref_rule_agrees(self) -> None:
        assert (
            branch_inventory.pool_for_ref(merged=True, park_carried=True, parked=False) == Pool.OPEN
        )

    def test_the_sweep_emits_no_delete_action_for_it(self, repo: Path) -> None:
        _park_carried(repo, "carried")
        inventory = build_inventory(repo, _CONFIG)
        document = branch_sweep.report_json(inventory, cap=10, config=_CONFIG)
        entry = next(b for b in document["branches"] if b["name"] == "carried")
        assert entry["group"] == "park-carried"
        assert entry["action"] is None


class TestParkCarriedBranchIsNotAdvisedForDeletion:
    def test_the_report_prints_no_delete_command_for_it(self, repo: Path) -> None:
        _park_carried(repo, "carried")
        inventory = build_inventory(repo, _CONFIG)
        assert inventory.records["carried"].state == BranchState.PARK_CARRIED
        text = "\n".join(branch_sweep.render_report(inventory, _CONFIG, cap=10))
        assert "delete-branch carried" not in text
        assert "git push origin --delete carried" not in text

    def test_clean_sweep_never_deletes_it(self, repo: Path) -> None:
        _park_carried(repo, "carried")
        branch_cleanup.clean_sweep(repo, _CONFIG, dry_run=False)
        assert "carried" in _branches(repo)
