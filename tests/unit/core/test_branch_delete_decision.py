"""The one branch-delete decision, over real git with a bare origin.

A branch may go when it is an ancestor of the remote default, or of a holder: another
remote branch whose live tip equals its tracking ref. A holder is never itself a
candidate of the same run, a checked-out branch is detached or refused, and a remote
delete accepts only the default, a declared integration line or a ``release/*`` holder.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_delete_decision import (
    DeleteDecision,
    Scope,
    decide_deletions,
    detach_for_delete,
    live_heads,
)
from claude_code_hooks_daemon.core.live_agent_work import LiveCheck

_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def _idle(_branch: str, _tree: Path | None) -> str | None:
    """A liveness check that finds nothing running."""
    return None


def git(cwd: Path, *args: str) -> str:
    """Run git in ``cwd`` and return stdout; a failure raises."""
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=_ENV, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


class World:
    """A bare origin, a working clone of it and a second clone that pushes behind its back."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.origin = root / "origin.git"
        self.work = root / "work"
        self.other = root / "other"
        subprocess.run(
            ["git", "init", "--bare", "-b", "main", str(self.origin)],
            env=_ENV,
            check=True,
            capture_output=True,
        )
        git(root, "clone", str(self.origin), str(self.work))
        git(self.work, "checkout", "-B", "main")
        self.commit("base.txt")
        git(self.work, "push", "-u", "origin", "main")
        git(self.work, "remote", "set-head", "origin", "main")

    def commit(self, filename: str, *, cwd: Path | None = None) -> str:
        """Commit a new file in ``cwd`` (the work clone by default)."""
        where = cwd or self.work
        (where / filename).write_text(filename)
        git(where, "add", filename)
        git(where, "commit", "-m", f"add {filename}")
        return git(where, "rev-parse", "HEAD")

    def branch(self, name: str, start: str, *files: str) -> None:
        """Create ``name`` from ``start`` with one commit per file, pushed."""
        git(self.work, "checkout", "-b", name, start)
        for filename in files:
            self.commit(filename)
        git(self.work, "push", "-u", "origin", name)
        git(self.work, "checkout", "main")

    def merge_to_main(self, name: str) -> None:
        """Fast-forward main to ``name`` and push it."""
        git(self.work, "merge", "--ff-only", name)
        git(self.work, "push", "origin", "main")

    def decide(
        self,
        names: list[str],
        scope: Scope = Scope.LOCAL,
        *,
        live: bool = True,
        live_check: LiveCheck | None = None,
        config: BranchesConfig | None = None,
    ) -> dict[str, DeleteDecision]:
        """The decision for ``names`` after a fetch, with the live heads read when asked."""
        git(self.work, "fetch", "origin", "--prune")
        settings = config or BranchesConfig()
        heads = live_heads(self.work, settings.remote) if live else None
        return decide_deletions(
            self.work,
            settings,
            "main",
            names,
            scope=scope,
            live_tips=heads,
            live_check=live_check,
            refusals=(),
        )

    def worktree(self, name: str) -> Path:
        """A linked worktree with ``name`` checked out."""
        path = self.root / f"wt-{name.replace('/', '-')}"
        git(self.work, "worktree", "add", str(path), name)
        return path


@pytest.fixture
def world(tmp_path: Path) -> World:
    """A fresh world."""
    return World(tmp_path)


def test_default_merged_branch_is_allowed_both_scopes(world: World) -> None:
    world.branch("done", "main", "a.txt")
    world.merge_to_main("done")
    for scope in (Scope.LOCAL, Scope.REMOTE):
        verdict = world.decide(["done"], scope)["done"]
        assert verdict.allowed, verdict.refusal
        assert verdict.proof == "default"


def test_a_per_branch_refusal_callable_keeps_the_branch(world: World) -> None:
    world.branch("done", "main", "a.txt")
    world.merge_to_main("done")
    world.branch("kept", "main", "k.txt")
    world.merge_to_main("kept")
    git(world.work, "fetch", "origin")
    out = decide_deletions(
        world.work,
        BranchesConfig(),
        "main",
        ["done", "kept"],
        scope=Scope.LOCAL,
        live_tips=live_heads(world.work, "origin"),
        refusals=[lambda name: "on the keep list" if name == "kept" else None],
    )
    assert out["done"].allowed
    assert not out["kept"].allowed
    assert out["kept"].refusal == "kept: on the keep list"


def test_unmerged_branch_is_refused(world: World) -> None:
    world.branch("wip", "main", "a.txt")
    verdict = world.decide(["wip"])["wip"]
    assert not verdict.allowed
    assert verdict.refusal


def test_the_refusal_says_only_another_remote_branch_holds_work(world: World) -> None:
    """A branch's own remote copy is not a holder (#817), and the wording says so."""
    world.branch("wip", "main", "a.txt")
    verdict = world.decide(["wip"])["wip"]
    assert not verdict.allowed
    assert "held by another live remote branch" in (verdict.refusal or "")


def _decide_with_own_copy(
    world: World, name: str, scope: Scope = Scope.LOCAL, *, own_copy_proves: bool = True
) -> DeleteDecision:
    """``name``'s verdict, with the live remote read, as a caller that opts in asks it."""
    git(world.work, "fetch", "origin", "--prune")
    return decide_deletions(
        world.work,
        BranchesConfig(),
        "main",
        [name],
        scope=scope,
        live_tips=live_heads(world.work, "origin"),
        refusals=(),
        own_copy_proves=own_copy_proves,
    )[name]


def test_an_own_copy_at_exactly_the_tip_proves_a_local_delete_when_asked(world: World) -> None:
    """The caller's opt-in (GitHub #817): the live own copy at the exact local tip proves it."""
    world.branch("wip", "main", "a.txt")
    verdict = _decide_with_own_copy(world, "wip")
    assert verdict.allowed, verdict.refusal
    assert verdict.proof == "own-copy"
    assert verdict.holder == "wip"
    assert verdict.holder_tip == git(world.work, "rev-parse", "refs/heads/wip")


def test_an_own_copy_proves_nothing_unless_the_caller_asks(world: World) -> None:
    world.branch("wip", "main", "a.txt")
    verdict = _decide_with_own_copy(world, "wip", own_copy_proves=False)
    assert not verdict.allowed
    assert verdict.unproven


def test_an_own_copy_never_proves_its_own_remote_delete(world: World) -> None:
    """Opting in changes the LOCAL scope only: the remote copy keeps its own proof."""
    world.branch("wip", "main", "a.txt")
    verdict = _decide_with_own_copy(world, "wip", Scope.REMOTE)
    assert not verdict.allowed
    assert verdict.unproven


def test_a_remote_copy_ahead_of_the_local_tip_does_not_prove_it(world: World) -> None:
    world.branch("wip", "main", "a.txt")
    git(world.work, "checkout", "-q", "-b", "side", "wip")
    world.commit("b.txt")
    git(world.work, "push", "origin", "side:wip")
    git(world.work, "checkout", "-q", "main")
    git(world.work, "branch", "-D", "side")
    verdict = _decide_with_own_copy(world, "wip")
    assert not verdict.allowed
    assert verdict.unproven


def test_a_checked_out_branch_is_not_proven_by_its_own_copy(world: World) -> None:
    """Q33: a checked-out branch needs a durable holder; its own copy is not one."""
    world.branch("wip", "main", "a.txt")
    world.worktree("wip")
    verdict = _decide_with_own_copy(world, "wip")
    assert not verdict.allowed


def test_a_release_line_merged_into_the_default_is_deletable(world: World) -> None:
    world.branch("release/1", "main", "a.txt")
    world.merge_to_main("release/1")
    for scope in (Scope.LOCAL, Scope.REMOTE):
        verdict = world.decide(["release/1"], scope)["release/1"]
        assert verdict.allowed, verdict.refusal
        assert verdict.proof == "default"


def test_an_unmerged_release_line_is_refused_even_when_a_feature_holds_it(world: World) -> None:
    world.branch("release/1", "main", "a.txt")
    world.branch("feature/holder", "release/1", "h.txt")
    for scope in (Scope.LOCAL, Scope.REMOTE):
        verdict = world.decide(["release/1"], scope)["release/1"]
        assert not verdict.allowed
        assert "release" in (verdict.refusal or "")


def test_an_integration_line_is_protected_until_merged_into_the_default(world: World) -> None:
    config = BranchesConfig(integration_lines=["stable/*"])
    world.branch("stable/1", "main", "a.txt")
    unmerged = world.decide(["stable/1"], config=config)["stable/1"]
    assert not unmerged.allowed
    assert "integration line" in (unmerged.refusal or "")
    world.merge_to_main("stable/1")
    assert world.decide(["stable/1"], config=config)["stable/1"].allowed


def _squash_into_main(world: World, name: str) -> None:
    """Land ``name`` on main as ONE new commit (no ancestry link) and push main."""
    git(world.work, "merge", "--squash", name)
    git(world.work, "commit", "-m", f"squash {name}")
    git(world.work, "push", "origin", "main")


def test_a_squash_merged_branch_is_not_merged(world: World) -> None:
    world.branch("sq", "main", "a.txt", "b.txt")
    _squash_into_main(world, "sq")
    for scope in (Scope.LOCAL, Scope.REMOTE):
        verdict = world.decide(["sq"], scope)["sq"]
        assert not verdict.allowed
        assert verdict.unproven


def test_a_patch_equivalent_branch_is_superseded_not_merged(world: World) -> None:
    world.branch("pick", "main", "a.txt", "b.txt")
    git(world.work, "commit", "--allow-empty", "-m", "interleaved")
    git(world.work, "cherry-pick", "pick~1", "pick")
    git(world.work, "push", "origin", "main")
    verdict = world.decide(["pick"])["pick"]
    # Not an ancestor of the default, but the owner's rule (#628) holds its work safe.
    assert verdict.allowed
    assert verdict.proof == "superseded"


def test_a_branch_squash_merged_into_a_feature_is_held_only_when_the_patch_is_equal(
    world: World,
) -> None:
    world.branch("sq", "main", "a.txt")
    world.branch("feature/holder", "main")
    git(world.work, "checkout", "feature/holder")
    git(world.work, "merge", "--squash", "sq")
    git(world.work, "commit", "-m", "squash sq into the feature")
    git(world.work, "push", "origin", "feature/holder")
    git(world.work, "checkout", "main")
    # One commit squashed is the same patch, so the owner's rule (#628) holds it.
    verdict = world.decide(["sq"])["sq"]
    assert verdict.allowed
    assert verdict.proof == "superseded"
    assert verdict.holders == ("origin/feature/holder",)
    # Two commits squashed into one are NOT patch-equivalent to either.
    world.branch("sq2", "main", "b.txt", "c.txt")
    git(world.work, "checkout", "feature/holder")
    git(world.work, "merge", "--squash", "sq2")
    git(world.work, "commit", "-m", "squash sq2 into the feature")
    git(world.work, "push", "origin", "feature/holder")
    git(world.work, "checkout", "main")
    two = world.decide(["sq2"])["sq2"]
    assert not two.allowed
    assert two.unproven


def test_a_stale_tracking_ref_for_a_typed_holder_is_refused(world: World) -> None:
    world.branch("small", "main", "a.txt")
    world.branch("feature/holder", "small", "h.txt")
    git(world.work, "fetch", "origin")
    clone = world.root / "pusher"
    git(world.root, "clone", str(world.origin), str(clone))
    git(clone, "checkout", "-B", "feature/holder", "origin/feature/holder")
    git(clone, "reset", "--hard", "main")
    git(clone, "push", "--force", "origin", "feature/holder")
    heads = live_heads(world.work, "origin")
    verdict = decide_deletions(
        world.work,
        BranchesConfig(),
        "main",
        ["small"],
        scope=Scope.LOCAL,
        live_tips=heads,
        refusals=(),
    )["small"]
    assert not verdict.allowed


def test_build_on_unmerged_release_shape_is_refused_local_and_remote(world: World) -> None:
    world.branch("release/x", "main", "r.txt")
    world.branch("fix/a", "release/x", "f.txt")
    git(world.work, "checkout", "release/x")
    for scope in (Scope.LOCAL, Scope.REMOTE):
        out = world.decide(["release/x", "fix/a"], scope)
        assert not out["release/x"].allowed
        assert not out["fix/a"].allowed


def test_holder_in_the_same_batch_is_refused(world: World) -> None:
    world.branch("a", "main", "a.txt")
    world.branch("b", "a", "b.txt")
    out = world.decide(["a", "b"])
    assert not out["a"].allowed
    assert not out["b"].allowed
    assert "held by b, which is in this same run" in (out["a"].refusal or "")


def test_mutual_holders_prove_neither(world: World) -> None:
    world.branch("a", "main", "a.txt")
    git(world.work, "branch", "b", "a")
    git(world.work, "push", "origin", "b")
    out = world.decide(["a", "b"])
    assert not out["a"].allowed
    assert not out["b"].allowed


def test_chain_does_not_vouch_when_the_end_is_in_the_batch(world: World) -> None:
    world.branch("a", "main", "a.txt")
    world.branch("b", "a", "b.txt")
    world.branch("c", "b", "c.txt")
    out = world.decide(["a", "b", "c"])
    assert not any(verdict.allowed for verdict in out.values())
    # With the end of the chain left out, it holds both of the others.
    survivors = world.decide(["a", "b"])
    assert survivors["a"].holder == "c"
    assert survivors["b"].holder == "c"
    assert all(verdict.allowed for verdict in survivors.values())


def test_chain_member_alone_is_held_by_a_surviving_branch(world: World) -> None:
    world.branch("a", "main", "a.txt")
    world.branch("b", "a", "b.txt")
    out = world.decide(["a"])
    assert out["a"].allowed
    assert out["a"].proof == "holder"
    assert out["a"].holder == "b"


def test_positive_case_local_ok_remote_refused_for_feature_holder(world: World) -> None:
    world.branch("feat", "main", "f.txt")
    world.branch("other", "feat", "o.txt")
    local = world.decide(["feat"], Scope.LOCAL)["feat"]
    assert local.allowed
    assert local.holder == "other"
    remote = world.decide(["feat"], Scope.REMOTE)["feat"]
    assert not remote.allowed


def test_release_holder_allows_remote_delete(world: World) -> None:
    world.branch("feat", "main", "f.txt")
    world.branch("release/y", "feat", "r.txt")
    remote = world.decide(["feat"], Scope.REMOTE)["feat"]
    assert remote.allowed, remote.refusal
    assert remote.holder == "release/y"


def test_stale_holder_is_refused(world: World) -> None:
    world.branch("feat", "main", "f.txt")
    world.branch("other", "feat", "o.txt")
    git(world.work, "fetch", "origin")
    git(world.root, "clone", str(world.origin), str(world.other))
    git(world.other, "checkout", "-B", "other", "origin/main")
    world.commit("x.txt", cwd=world.other)
    git(world.other, "push", "--force", "origin", "other")
    heads = live_heads(world.work, "origin")
    out = decide_deletions(
        world.work,
        BranchesConfig(),
        "main",
        ["feat"],
        scope=Scope.LOCAL,
        live_tips=heads,
        refusals=(),
    )
    assert not out["feat"].allowed


def test_unreadable_live_listing_refuses_every_proof(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "claude_code_hooks_daemon.core.branch_delete_decision.live_heads",
        lambda *_args, **_kwargs: None,
    )
    world.branch("feat", "main", "f.txt")
    world.branch("other", "feat", "o.txt")
    assert not world.decide(["feat"], live=False)["feat"].allowed
    world.branch("done", "main", "d.txt")
    world.merge_to_main("done")
    assert not world.decide(["done"], live=False)["done"].allowed
    assert not world.decide(["done"], Scope.REMOTE, live=False)["done"].allowed


def test_checked_out_in_main_checkout_is_refused(world: World) -> None:
    world.branch("done", "main", "a.txt")
    world.merge_to_main("done")
    git(world.work, "checkout", "done")
    assert not world.decide(["done"])["done"].allowed


def test_default_proven_idle_clean_worktree_is_detached_then_deleted(world: World) -> None:
    world.branch("done", "main", "a.txt")
    world.merge_to_main("done")
    tree = world.worktree("done")
    verdict = world.decide(["done"], live_check=_idle)["done"]
    assert verdict.allowed, verdict.refusal
    assert verdict.checkout == tree
    assert detach_for_delete(world.work, verdict) is None
    again = world.decide(["done"], live_check=_idle)["done"]
    assert again.allowed
    assert again.checkout is None
    assert git(tree, "rev-parse", "HEAD") == git(world.work, "rev-parse", "refs/heads/done")


def test_default_proven_worktree_with_only_ignored_files_is_still_clean(world: World) -> None:
    world.branch("done", "main", "a.txt")
    world.merge_to_main("done")
    tree = world.worktree("done")
    exclude = Path(git(tree, "rev-parse", "--git-path", "info/exclude"))
    exclude = exclude if exclude.is_absolute() else tree / exclude
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text("ignored.log\n")
    (tree / "ignored.log").write_text("x")
    assert world.decide(["done"], live_check=_idle)["done"].allowed


def test_default_proven_dirty_worktree_is_refused(world: World) -> None:
    world.branch("done", "main", "a.txt")
    world.merge_to_main("done")
    tree = world.worktree("done")
    (tree / "scratch.txt").write_text("work")
    assert not world.decide(["done"], live_check=_idle)["done"].allowed


def test_default_proven_live_worktree_is_refused(world: World) -> None:
    world.branch("done", "main", "a.txt")
    world.merge_to_main("done")
    world.worktree("done")
    out = world.decide(["done"], live_check=lambda _n, _p: "a live agent")["done"]
    assert not out.allowed
    assert "live" in (out.refusal or "")


_LINES = BranchesConfig(integration_lines=["release/*"])


def _busy(_branch: str, _tree: Path | None) -> str | None:
    """A liveness check that finds an agent running."""
    return "a live agent"


def _line_held_worktree(world: World) -> Path:
    """``feat`` checked out in a worktree, merged into the pushed line ``release/1``."""
    world.branch("feat", "main", "f.txt")
    world.branch("release/1", "feat", "r.txt")
    return world.worktree("feat")


def test_a_worktree_branch_held_by_a_pushed_declared_line_may_go(world: World) -> None:
    """A merge into a declared integration line finishes a branch (owner ruling Q33)."""
    _line_held_worktree(world)
    verdict = world.decide(["feat"], live_check=_idle, config=_LINES)["feat"]
    assert verdict.allowed, verdict.refusal
    assert (verdict.proof, verdict.holder) == ("holder", "release/1")


def test_a_line_holder_is_found_past_an_ordinary_holder(world: World) -> None:
    _line_held_worktree(world)
    world.branch("another", "feat", "x.txt")
    verdict = world.decide(["feat"], live_check=_idle, config=_LINES)["feat"]
    assert verdict.allowed, verdict.refusal
    assert verdict.holder == "release/1"


def test_an_undeclared_line_does_not_prove_a_worktree_branch(world: World) -> None:
    _line_held_worktree(world)
    verdict = world.decide(["feat"], live_check=_idle)["feat"]
    assert not verdict.allowed
    assert "held elsewhere on origin/" in (verdict.refusal or "")
    assert "checked out here; only the default or a pushed, declared integration line" in (
        verdict.refusal or ""
    )
    assert "remove its worktree and then run delete-branch" in (verdict.refusal or "")


def test_a_dirty_worktree_held_by_a_line_is_refused(world: World) -> None:
    tree = _line_held_worktree(world)
    (tree / "scratch.txt").write_text("work")
    assert not world.decide(["feat"], live_check=_idle, config=_LINES)["feat"].allowed


def test_a_live_worktree_held_by_a_line_is_refused(world: World) -> None:
    _line_held_worktree(world)
    assert not world.decide(["feat"], live_check=_busy, config=_LINES)["feat"].allowed


def test_holder_proven_worktree_is_refused_even_when_idle(world: World) -> None:
    world.branch("feat", "main", "f.txt")
    world.branch("other", "feat", "o.txt")
    world.worktree("feat")
    verdict = world.decide(["feat"], live_check=_idle)["feat"]
    assert not verdict.allowed
    assert "held elsewhere on origin/" in (verdict.refusal or "")
    assert "checked out here; only the default or a pushed, declared integration line" in (
        verdict.refusal or ""
    )
    assert "remove its worktree and then run delete-branch" in (verdict.refusal or "")
    assert "neither merged" not in (verdict.refusal or "")
