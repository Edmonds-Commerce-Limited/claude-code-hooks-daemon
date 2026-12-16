"""The default a LOCAL delete proves against: the remote's tracking ref, or the local default.

The local default proves only when the repository has no remote configured at all. A
remote that is configured but whose default tracking ref is missing or stale never
falls back to the local default.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_delete_decision import (
    DeleteDecision,
    Scope,
    decide_deletions,
    live_heads,
)

_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def git(cwd: Path, *args: str) -> str:
    """Run git in ``cwd`` and return stdout; a failure raises."""
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=_ENV, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _commit(repo: Path, filename: str) -> None:
    (repo / filename).write_text(filename)
    git(repo, "add", filename)
    git(repo, "commit", "-m", f"add {filename}")


def _local_repo(root: Path) -> Path:
    """A repository with one commit on ``main`` and no remote."""
    repo = root / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    _commit(repo, "base.txt")
    return repo


def _branch(repo: Path, name: str, *, merged: bool) -> None:
    git(repo, "checkout", "-b", name)
    _commit(repo, f"{name}.txt")
    git(repo, "checkout", "main")
    if merged:
        git(repo, "merge", "--no-ff", "-m", f"merge {name}", name)


def _with_origin(root: Path) -> Path:
    """A clone of a bare origin holding ``main``, fetched."""
    bare = root / "origin.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(bare)],
        env=_ENV,
        check=True,
        capture_output=True,
    )
    work = root / "work"
    git(root, "clone", str(bare), str(work))
    git(work, "checkout", "-B", "main")
    _commit(work, "base.txt")
    git(work, "push", "-u", "origin", "main")
    return work


def _decide(repo: Path, names: list[str], *, live: bool = False) -> dict[str, DeleteDecision]:
    config = BranchesConfig()
    heads = live_heads(repo, config.remote) if live else None
    return decide_deletions(
        repo, config, "main", names, scope=Scope.LOCAL, live_tips=heads, refusals=()
    )


class TestNoRemoteConfigured:
    """With no remote at all the local default is the proof target."""

    def test_a_merged_branch_is_deletable_and_an_unmerged_one_is_refused(
        self, tmp_path: Path
    ) -> None:
        repo = _local_repo(tmp_path)
        _branch(repo, "done", merged=True)
        _branch(repo, "wip", merged=False)

        verdicts = _decide(repo, ["done", "wip"])

        assert verdicts["done"].allowed is True
        assert verdicts["done"].proof == "default"
        assert verdicts["wip"].allowed is False

    def test_the_default_itself_is_never_a_candidate(self, tmp_path: Path) -> None:
        repo = _local_repo(tmp_path)
        git(repo, "checkout", "-b", "other")

        assert _decide(repo, ["main"])["main"].allowed is False

    def test_main_and_master_without_init_default_branch_is_ambiguous(self, tmp_path: Path) -> None:
        repo = _local_repo(tmp_path)
        git(repo, "branch", "master")
        _branch(repo, "done", merged=True)

        verdict = _decide(repo, ["done"])["done"]

        assert verdict.allowed is False
        assert "ambiguous" in (verdict.refusal or "")

    def test_init_default_branch_resolves_main_and_master(self, tmp_path: Path) -> None:
        repo = _local_repo(tmp_path)
        git(repo, "branch", "master")
        git(repo, "config", "init.defaultBranch", "main")
        _branch(repo, "done", merged=True)

        assert _decide(repo, ["done"])["done"].allowed is True

    def test_the_project_default_config_resolves_main_and_master_first(
        self, tmp_path: Path
    ) -> None:
        repo = _local_repo(tmp_path)
        git(repo, "branch", "master")
        git(repo, "config", "init.defaultBranch", "master")
        _branch(repo, "done", merged=True)

        verdicts = decide_deletions(
            repo,
            BranchesConfig(default="main"),
            "main",
            ["done"],
            scope=Scope.LOCAL,
            live_tips=None,
            refusals=(),
        )

        assert verdicts["done"].allowed is True
        assert verdicts["done"].holder == "main"

    def test_a_configured_default_that_does_not_exist_falls_through_to_init_default(
        self, tmp_path: Path
    ) -> None:
        repo = _local_repo(tmp_path)
        git(repo, "branch", "master")
        git(repo, "config", "init.defaultBranch", "main")
        _branch(repo, "done", merged=True)

        verdicts = decide_deletions(
            repo,
            BranchesConfig(default="trunk"),
            "main",
            ["done"],
            scope=Scope.LOCAL,
            live_tips=None,
            refusals=(),
        )

        assert verdicts["done"].allowed is True


class TestARemoteIsConfigured:
    """A configured remote is proved through its tracking ref only."""

    def test_merged_only_into_the_unpushed_local_main_is_refused(self, tmp_path: Path) -> None:
        work = _with_origin(tmp_path)
        _branch(work, "done", merged=True)

        verdict = _decide(work, ["done"])["done"]

        assert verdict.allowed is False
        assert verdict.unproven is True

    def test_a_missing_tracking_ref_refuses_and_never_uses_the_local_default(
        self, tmp_path: Path
    ) -> None:
        work = _with_origin(tmp_path)
        _branch(work, "done", merged=True)
        git(work, "update-ref", "-d", "refs/remotes/origin/main")

        assert _decide(work, ["done"])["done"].allowed is False

    def test_a_stale_tracking_ref_uses_the_remote_proof_not_the_local_default(
        self, tmp_path: Path
    ) -> None:
        work = _with_origin(tmp_path)
        _branch(work, "done", merged=True)
        git(work, "push", "origin", "main")
        other = tmp_path / "other"
        git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))
        _commit(other, "later.txt")
        git(other, "push", "origin", "main")

        # The live main moved on, so the stored tracking ref is stale: nothing proves.
        assert _decide(work, ["done"], live=True)["done"].allowed is False
        git(work, "fetch", "origin")
        assert _decide(work, ["done"], live=True)["done"].allowed is True
