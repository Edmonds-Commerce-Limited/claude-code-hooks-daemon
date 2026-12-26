"""One open-pool count and one verdict for the guard, branch-preflight and the banner (#763).

The creation guard (a branch create, a sub-agent dispatch, a new plan), ``branch-preflight``
and the pool-pressure banner are all asked about the same repository state here, over real
git repositories with a bare ``origin``. They must report the same open-pool count and the
same verdict at every count around ``cap`` and ``cap + creation_grace``, for remote-only
branches (live and stale) and from a linked worktree.

Treatment pinned for remote-only branches: a remote-tracking ref is counted whether or not
its branch still exists on the remote (the guard reads refs offline), the same in all three.
A stale tracking ref cannot be told from a live one without asking the remote, so the
refusal names ``git fetch --prune`` as the way to clear one.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, Config
from claude_code_hooks_daemon.core import Decision
from claude_code_hooks_daemon.core.branch_creation import LABELS_RELATIVE_PATH, read_labels
from claude_code_hooks_daemon.core.branch_inventory import CACHE_RELATIVE_PATH, Pool
from claude_code_hooks_daemon.core.branch_ladder import LadderLevel, try_pool_pressures
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_branch_preflight
from claude_code_hooks_daemon.handlers.pre_tool_use.branch_creation_guard import (
    BranchCreationGuardHandler,
)
from tests.support.git_fixtures import content_tree
from tests.support.ladder_repo import git

CAP = 4
GRACE = 2
KINDS = ("branch", "dispatch", "mkplan")


def _unmerged(repo: Path, label: str) -> str:
    """A commit one past ``main`` that holds content the default lacks."""
    base = git(repo, "rev-parse", "main^{tree}")
    return git(repo, "commit-tree", content_tree(repo, base), "-p", "main", "-m", label)


def build(
    tmp_path: Path,
    *,
    local: int,
    live_remote: int = 0,
    stale: int = 0,
    count_remote: bool = True,
) -> Path:
    """A clone of a bare origin: ``local`` unpushed branches, then remote-only ones."""
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "repo"
    git(tmp_path, "clone", "-q", str(origin), str(repo))
    # A remote-only branch is this clone's own only when its tip is authored by user.email.
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "checkout", "-q", "-b", "main")
    git(repo, "commit", "-q", "--allow-empty", "-m", "root")
    git(repo, "push", "-q", "-u", "origin", "main")
    git(repo, "remote", "set-head", "origin", "main")
    for index in range(local):
        git(repo, "update-ref", f"refs/heads/work-{index:02d}", _unmerged(repo, f"w{index}"))
    for index in range(live_remote):
        git(
            repo,
            "push",
            "-q",
            "origin",
            f"{_unmerged(repo, f'l{index}')}:refs/heads/ci/live-{index}",
        )
    for index in range(stale):
        git(
            repo,
            "push",
            "-q",
            "origin",
            f"{_unmerged(repo, f's{index}')}:refs/heads/ci/gone-{index}",
        )
    git(repo, "fetch", "-q", "origin")
    for index in range(stale):
        git(origin, "update-ref", "-d", f"refs/heads/ci/gone-{index}")
    (repo / ".claude" / "hooks-daemon").mkdir(parents=True)
    _write_config(repo, count_remote)
    return repo


def _write_config(root: Path, count_remote: bool) -> None:
    (root / ".claude").mkdir(exist_ok=True)
    (root / ".claude" / "hooks-daemon.yaml").write_text(
        "version: '2.0'\nbranches:\n  default: main\n  wip:\n    mode: block\n"
        f"    cap: {CAP}\n    creation_grace: {GRACE}\n"
        f"    count_remote: {str(count_remote).lower()}\n",
        encoding="utf-8",
    )


def _config(root: Path) -> BranchesConfig:
    return Config.load_or_default(Config.project_config_path(root)).branches


def _hook_input(kind: str, root: Path) -> dict[str, Any]:
    tool_input: dict[str, Any]
    if kind == "dispatch":
        return {
            "session_id": "s1",
            "cwd": str(root),
            "tool_name": "Agent",
            "tool_input": {"prompt": "work", "subagent_type": "general-purpose"},
        }
    command = 'CLAUDE/Plan/mkplan.bash "new-thing"' if kind == "mkplan" else "git switch -c fresh-x"
    tool_input = {"command": command}
    return {"session_id": "s1", "cwd": str(root), "tool_name": "Bash", "tool_input": tool_input}


def guard_refuses(kind: str, root: Path) -> tuple[bool, str]:
    """Whether the guard denies this kind of new work, and its reason."""
    handler = BranchCreationGuardHandler()
    handler._branches = _config(root)
    handler._project_root_override = root
    hook_input = _hook_input(kind, root)
    if not handler.matches(hook_input):
        return False, ""
    result = handler.handle(hook_input)
    return result.decision == Decision.DENY, result.reason or ""


def preflight(
    root: Path, capsys: pytest.CaptureFixture[str], *, as_json: bool, name: str = "fresh-x"
) -> Any:
    """Run ``branch-preflight`` against ``root``: the JSON document, or the printed text."""
    argv = ["--project-root", str(root), "branch-preflight", name]
    if as_json:
        argv.append("--json")
    args = build_parser().parse_args(argv)
    args.project_root = root
    capsys.readouterr()
    cmd_branch_preflight(args)
    out = capsys.readouterr().out
    return json.loads(out) if as_json else out


def banner(root: Path) -> tuple[int, LadderLevel] | None:
    """The banner's open-pool count and level, or None when the pool is below warn."""
    labels = read_labels(root / LABELS_RELATIVE_PATH)
    for pressure in try_pool_pressures(root, _config(root), labels).pressures:
        if pressure.pool == Pool.OPEN:
            return pressure.count, pressure.level
    return None


@pytest.mark.parametrize(
    "count", [CAP - 1, CAP, CAP + 1, CAP + GRACE - 1, CAP + GRACE, CAP + GRACE + 1]
)
def test_guard_preflight_and_banner_agree_at_every_count(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], count: int
) -> None:
    root = build(tmp_path, local=count)
    expected_refused = count >= CAP + GRACE
    document = preflight(root, capsys, as_json=True)
    assert document["may_create"] is (not expected_refused)
    assert document["open_pool"]["count"] == count
    assert document["open_pool"]["refuse_at"] == CAP + GRACE
    for kind in KINDS:
        refused, _reason = guard_refuses(kind, root)
        assert refused is expected_refused, f"{kind} at {count} open"
    reading = banner(root)
    if expected_refused:
        assert reading is not None and reading[1] == LadderLevel.BLOCK
        assert reading[0] == count
    else:
        assert reading is None or (reading[1] != LadderLevel.BLOCK and reading[0] == count)


def test_a_dispatch_between_the_cap_and_the_grace_is_not_refused_but_a_branch_warns(
    tmp_path: Path,
) -> None:
    root = build(tmp_path, local=CAP + 1)
    assert guard_refuses("dispatch", root)[0] is False
    assert guard_refuses("mkplan", root)[0] is False
    assert guard_refuses("branch", root)[0] is False
    handler = BranchCreationGuardHandler()
    handler._branches = _config(root)
    handler._project_root_override = root
    result = handler.handle(_hook_input("branch", root))
    assert result.decision == Decision.ALLOW
    assert result.context, "a branch creation between the cap and the grace warns"


def test_the_branch_being_created_is_not_counted_against_its_own_creation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = build(tmp_path, local=CAP + GRACE - 1)
    assert preflight(root, capsys, as_json=True)["may_create"] is True
    assert guard_refuses("branch", root)[0] is False


@pytest.mark.parametrize("kind", KINDS)
def test_remote_only_branches_are_counted_the_same_by_all_three(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    """Two local, two live remote-only ``ci/*`` (no local ref), two stale tracking refs: six."""
    root = build(tmp_path, local=2, live_remote=2, stale=2)
    document = preflight(root, capsys, as_json=True)
    assert document["open_pool"]["count"] == 6
    assert document["may_create"] is False
    reading = banner(root)
    assert reading is not None and reading[0] == 6 and reading[1] == LadderLevel.BLOCK
    refused, reason = guard_refuses(kind, root)
    assert refused is True
    assert "Open work branches: 6" in reason


def test_remote_only_branches_are_not_counted_when_count_remote_is_off(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = build(tmp_path, local=2, live_remote=2, stale=2, count_remote=False)
    assert preflight(root, capsys, as_json=True)["open_pool"]["count"] == 2
    assert banner(root) is None
    assert all(guard_refuses(kind, root)[0] is False for kind in KINDS)


@pytest.mark.parametrize("kind", KINDS)
def test_a_refusal_with_remote_only_branches_names_the_prune_fix(tmp_path: Path, kind: str) -> None:
    root = build(tmp_path, local=2, live_remote=2, stale=2)
    refused, reason = guard_refuses(kind, root)
    assert refused is True
    assert "git fetch --prune origin" in reason


def test_the_preflight_report_names_the_prune_fix_too(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = build(tmp_path, local=2, live_remote=2, stale=2)
    assert "git fetch --prune origin" in preflight(root, capsys, as_json=False)


def test_a_refusal_with_only_local_branches_does_not_mention_pruning(tmp_path: Path) -> None:
    root = build(tmp_path, local=CAP + GRACE)
    assert "--prune" not in guard_refuses("dispatch", root)[1]


def test_preflight_prints_the_open_pool_not_the_held_open_list_against_the_cap(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = build(tmp_path, local=CAP + 1)
    out = preflight(root, capsys, as_json=False)
    assert f"Open pool: {CAP + 1} of cap {CAP}" in out
    assert f"the open pool refuses at {CAP + GRACE}" in out
    assert "active wip: 0" not in out


def test_preflight_omits_the_refusal_point_when_the_mode_is_not_block(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = build(tmp_path, local=CAP + 1)
    config_file = root / ".claude" / "hooks-daemon.yaml"
    config_file.write_text(
        config_file.read_text(encoding="utf-8").replace("mode: block", "mode: warn"),
        encoding="utf-8",
    )
    out = preflight(root, capsys, as_json=False)
    assert f"Open pool: {CAP + 1} of cap {CAP}" in out
    assert "refuses at" not in out


def test_preflight_prints_the_count_the_verdict_used_for_a_remote_only_name(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The named branch is left out of the verdict's count, so the printed count leaves it out."""
    root = build(tmp_path, local=1, live_remote=1)
    document = preflight(root, capsys, as_json=True, name="ci/live-0")
    assert document["open_pool"]["count"] == 1


def test_the_same_answer_from_a_linked_worktree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = build(tmp_path, local=CAP + GRACE)
    linked = tmp_path / "linked"
    git(root, "worktree", "add", "-q", "--detach", str(linked), "main")
    _write_config(linked, True)
    (linked / ".claude" / "hooks-daemon").mkdir(exist_ok=True)
    here = preflight(root, capsys, as_json=True)
    there = preflight(linked, capsys, as_json=True)
    assert there["open_pool"] == here["open_pool"]
    assert there["may_create"] is here["may_create"] is False
    for kind in KINDS:
        assert guard_refuses(kind, linked)[0] is True
    reading = banner(linked)
    assert reading is not None and reading[0] == CAP + GRACE


def test_a_recorded_proof_of_another_kind_takes_no_branch_out_of_the_pool(tmp_path: Path) -> None:
    """Only ancestry merges a branch; a squash is open work in every count (#1057)."""
    repo = build(tmp_path, local=CAP + GRACE)
    assert guard_refuses("branch", repo)[0]
    default = git(repo, "rev-parse", "origin/main")
    tips = git(repo, "for-each-ref", "--format=%(objectname)", "refs/heads/work-*").split()
    cache = repo / CACHE_RELATIVE_PATH
    cache.parent.mkdir(parents=True, exist_ok=True)
    proofs = {f"v6:{tip}:{default}": "content-preserved" for tip in tips}
    cache.write_text(json.dumps({"version": 7, "proofs": proofs}), encoding="utf-8")
    assert guard_refuses("branch", repo)[0]
