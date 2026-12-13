"""Branches held on remotes other than `branches.remote` (Plan 00665 G2): report only."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_sweep
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.other_remotes import OtherRemotes, collect_other_remotes

NOW = 1_800_000_000
DAY = 86_400


def _git(repo: Path, *args: str, days_ago: float = 0) -> None:
    stamp = f"@{int(NOW - days_ago * DAY)} +0000"
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_AUTHOR_DATE": stamp,
        "GIT_COMMITTER_DATE": stamp,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }
    subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )


def _commit(repo: Path, name: str, days_ago: float) -> None:
    (repo / f"{name}.txt").write_text(name)
    _git(repo, "add", f"{name}.txt")
    _git(repo, "commit", "-q", "-m", name, days_ago=days_ago)


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("other")
    for name in ("origin.git", "upstream.git"):
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(root / name)], check=True)
    clone = root / "clone"
    clone.mkdir()
    _git(clone, "init", "-q", "-b", "main")
    _git(clone, "remote", "add", "origin", str(root / "origin.git"))
    _git(clone, "remote", "add", "upstream", str(root / "upstream.git"))
    _commit(clone, "base", 30)
    _git(clone, "branch", "up-merged")
    _git(clone, "checkout", "-q", "-b", "up-open", "main")
    _commit(clone, "open", 10)
    _git(clone, "checkout", "-q", "main")
    _git(clone, "push", "-q", "origin", "main", "up-open")
    _git(clone, "push", "-q", "upstream", "up-merged", "up-open")
    _git(clone, "fetch", "-q", "--all")
    return clone


CONFIG = BranchesConfig()


def test_lists_other_remote_branches_with_age_and_merged(repo: Path) -> None:
    found = collect_other_remotes(repo, CONFIG, "refs/remotes/origin/main", now=NOW)
    assert found.failure is None
    by_name = {(b.remote, b.name): b for b in found.branches}
    assert set(by_name) == {("upstream", "up-merged"), ("upstream", "up-open")}
    assert by_name[("upstream", "up-merged")].merged is True
    assert by_name[("upstream", "up-open")].merged is False
    assert by_name[("upstream", "up-open")].age_days == 10


def test_unknown_default_leaves_merged_unknown(repo: Path) -> None:
    found = collect_other_remotes(repo, CONFIG, None, now=NOW)
    assert {b.merged for b in found.branches} == {None}


def test_listing_failure_is_reported_not_hidden(tmp_path: Path) -> None:
    found = collect_other_remotes(tmp_path / "missing", CONFIG, None, now=NOW)
    assert found.failure
    assert found.branches == ()


def test_report_has_section_and_json_key(repo: Path) -> None:
    inventory = build_inventory(repo, CONFIG, now=NOW)
    other = collect_other_remotes(repo, CONFIG, inventory.default_ref, now=NOW)
    text = "\n".join(branch_sweep.render_report(inventory, CONFIG, cap=5, other_remotes=other))
    assert "On other remotes" in text
    assert "upstream/up-open: 10 days old, not merged into" in text
    assert "upstream/up-merged:" in text
    document = branch_sweep.report_json(inventory, cap=5, config=CONFIG, other_remotes=other)
    rows = {(r["remote"], r["name"]): r for r in document["other_remotes"]["branches"]}
    assert rows[("upstream", "up-open")]["merged"] is False
    assert document["other_remotes"]["failure"] is None
    json.dumps(document)


def test_other_remotes_never_enter_pools(repo: Path) -> None:
    inventory = build_inventory(repo, CONFIG, now=NOW)
    other = collect_other_remotes(repo, CONFIG, inventory.default_ref, now=NOW)
    plain = branch_sweep.report_json(inventory, cap=5, config=CONFIG)
    with_other = branch_sweep.report_json(inventory, cap=5, config=CONFIG, other_remotes=other)
    assert plain["pools"] == with_other["pools"]
    assert plain["branches"] == with_other["branches"]
    assert "other_remotes" not in plain


def test_failure_renders_warning(repo: Path) -> None:
    inventory = build_inventory(repo, CONFIG, now=NOW)
    failed = OtherRemotes(branches=(), failure="boom")
    text = "\n".join(branch_sweep.render_report(inventory, CONFIG, cap=5, other_remotes=failed))
    assert "WARNING: branches on other remotes could not be listed: boom" in text


def test_merge_check_failure_is_unknown(repo: Path) -> None:
    import subprocess as sp

    real = sp.CompletedProcess(args=[], returncode=128, stdout="", stderr="bad")
    with patch("claude_code_hooks_daemon.core.other_remotes.run_git") as run:
        listing = sp.CompletedProcess(
            args=[],
            returncode=0,
            stdout="refs/remotes/upstream/x\t" + "a" * 40 + "\t5\n",
            stderr="",
        )
        run.side_effect = [listing, real]
        found = collect_other_remotes(repo, CONFIG, "refs/remotes/origin/main", now=NOW)
    assert found.branches[0].merged is None
