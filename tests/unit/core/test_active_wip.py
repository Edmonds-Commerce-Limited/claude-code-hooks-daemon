"""Tests for the shared active-wip ledger (``refs/hooks-daemon/active-wip``)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.core import active_wip
from claude_code_hooks_daemon.core.active_wip import (
    ACTIVE_WIP_REF,
    MAX_REASON_LENGTH,
    ActiveWipError,
    ActiveWipNotLedgered,
    active_wip_entries,
    active_wip_entry,
    add_active_wip,
    clear_active_wip,
    ledger_refusal,
    read_active_wip,
)
from tests.support.git_fixtures import git_setup_timeout


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


def _clone(origin: Path, target: Path) -> Path:
    subprocess.run(
        ["git", "clone", "-q", str(origin), str(target)],
        check=True,
        capture_output=True,
        timeout=git_setup_timeout(),
    )
    _git(target, "config", "user.email", "t@example.com")
    _git(target, "config", "user.name", "Tess")
    return target


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    bare = tmp_path / "origin.git"
    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", str(bare)],
        check=True,
        timeout=git_setup_timeout(),
    )
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init", "-q", "-b", "main")
    _git(seed, "config", "user.email", "t@example.com")
    _git(seed, "config", "user.name", "Tess")
    _git(seed, "commit", "-q", "--allow-empty", "-m", "root")
    _git(seed, "push", "-q", str(bare), "main")
    return bare


@pytest.fixture
def clone_a(origin: Path, tmp_path: Path) -> Path:
    return _clone(origin, tmp_path / "a")


@pytest.fixture
def clone_b(origin: Path, tmp_path: Path) -> Path:
    return _clone(origin, tmp_path / "b")


def _origin_branches(origin: Path) -> set[str]:
    blob = _git(origin, "cat-file", "blob", f"{ACTIVE_WIP_REF}:active-wip.json")
    return {entry["branch"] for entry in json.loads(blob)["entries"]}


class TestStore:
    def test_round_trip(self, clone_a: Path) -> None:
        result = add_active_wip(clone_a, "feat/x", "seat-1", "long running migration")
        assert result.pushed is True
        entry = active_wip_entry(clone_a, "feat/x", remote="origin")
        assert entry is not None
        assert (entry.branch, entry.seat, entry.reason) == (
            "feat/x",
            "seat-1",
            "long running migration",
        )
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", entry.set_at)
        assert [e.branch for e in active_wip_entries(clone_a, remote="origin")] == ["feat/x"]

    def test_ref_is_a_commit_with_a_single_file_tree(self, clone_a: Path) -> None:
        add_active_wip(clone_a, "feat/x", "s", "r")
        assert _git(clone_a, "cat-file", "-t", ACTIVE_WIP_REF) == "commit"
        assert _git(clone_a, "ls-tree", "--name-only", ACTIVE_WIP_REF) == "active-wip.json"

    def test_entry_absent_is_none(self, clone_a: Path) -> None:
        assert active_wip_entry(clone_a, "nope", remote="origin") is None
        assert active_wip_entries(clone_a, remote="origin") == []

    def test_add_is_idempotent_and_updates_the_reason(self, clone_a: Path) -> None:
        add_active_wip(clone_a, "feat/x", "s", "first")
        add_active_wip(clone_a, "feat/x", "s", "second")
        entries = active_wip_entries(clone_a, remote="origin")
        assert [(e.branch, e.reason) for e in entries] == [("feat/x", "second")]

    def test_clear_removes_only_that_entry_and_names_who(self, clone_a: Path) -> None:
        add_active_wip(clone_a, "a", "s", "r")
        add_active_wip(clone_a, "b", "s", "r")
        clear_active_wip(clone_a, "a", "Tess")
        assert [e.branch for e in active_wip_entries(clone_a, remote="origin")] == ["b"]
        assert "Tess" in _git(clone_a, "log", "-1", "--format=%B", ACTIVE_WIP_REF)

    def test_clear_of_an_unledgered_branch_raises(self, clone_a: Path) -> None:
        with pytest.raises(ActiveWipNotLedgered):
            clear_active_wip(clone_a, "ghost", "Tess")

    @pytest.mark.parametrize(
        ("branch", "seat", "reason"),
        [
            ("", "s", "r"),
            ("has space", "s", "r"),
            ("b", "", "r"),
            ("b", "s", ""),
            ("b", "s", "two\nlines"),
            ("b", "s", "x" * (MAX_REASON_LENGTH + 1)),
            ("b", "two\nlines", "r"),
        ],
    )
    def test_invalid_input_is_refused_before_any_write(
        self, clone_a: Path, branch: str, seat: str, reason: str
    ) -> None:
        with pytest.raises(ActiveWipError):
            add_active_wip(clone_a, branch, seat, reason)
        assert _git(clone_a, "for-each-ref", ACTIVE_WIP_REF) == ""

    def test_the_push_lands_on_origin(self, clone_a: Path, origin: Path) -> None:
        add_active_wip(clone_a, "feat/x", "s", "r")
        assert _origin_branches(origin) == {"feat/x"}


class TestPushFailure:
    def test_failed_push_is_reported_and_the_local_entry_stands(
        self, clone_a: Path, tmp_path: Path
    ) -> None:
        _git(clone_a, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
        result = add_active_wip(clone_a, "feat/x", "s", "r")
        assert result.pushed is False
        assert result.push_error
        assert result.retry_command is not None
        assert active_wip_entry(clone_a, "feat/x", remote="origin") is not None

    def test_no_remote_is_local_only_and_not_unavailable(self, tmp_path: Path) -> None:
        repo = tmp_path / "solo"
        repo.mkdir()
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "config", "user.email", "t@example.com")
        _git(repo, "config", "user.name", "Tess")
        result = add_active_wip(repo, "feat/x", "s", "r", remote="origin")
        assert result.pushed is False
        reading = read_active_wip(repo, remote="origin")
        assert reading.ledger_unavailable is False
        assert [e.branch for e in reading.entries] == ["feat/x"]

    def test_diverged_local_and_remote_entries_are_both_kept(
        self, clone_a: Path, clone_b: Path, origin: Path
    ) -> None:
        _git(clone_a, "remote", "set-url", "origin", "/nonexistent/origin.git")
        add_active_wip(clone_a, "x", "s", "local only")
        _git(clone_a, "remote", "set-url", "origin", str(origin))
        add_active_wip(clone_b, "y", "s", "from b")
        add_active_wip(clone_a, "z", "s", "from a")
        assert _origin_branches(origin) == {"x", "y", "z"}


class TestFailClosed:
    def test_fetch_failure_reads_the_local_copy_as_possibly_stale(
        self, clone_a: Path, tmp_path: Path
    ) -> None:
        add_active_wip(clone_a, "feat/x", "s", "r")
        _git(clone_a, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
        reading = read_active_wip(clone_a, remote="origin")
        assert reading.stale is True
        assert reading.ledger_unavailable is True
        assert reading.error
        assert [e.branch for e in reading.entries] == ["feat/x"]

    def test_ledger_refusal_refuses_every_branch_when_unavailable(
        self, clone_a: Path, tmp_path: Path
    ) -> None:
        _git(clone_a, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
        refusal = ledger_refusal(clone_a, "unrelated", remote="origin")
        assert refusal is not None
        assert "unavailable" in refusal

    def test_a_malformed_ledger_is_unavailable(self, clone_a: Path) -> None:
        add_active_wip(clone_a, "feat/x", "s", "r")
        tree = subprocess.run(
            ["git", "-C", str(clone_a), "mktree"],
            input="",
            capture_output=True,
            text=True,
            check=True,
            timeout=git_setup_timeout(),
        ).stdout.strip()
        commit = _git(clone_a, "commit-tree", tree, "-m", "empty tree")
        _git(clone_a, "update-ref", ACTIVE_WIP_REF, commit)
        _git(clone_a, "update-ref", "refs/hooks-daemon-remote/origin/active-wip", commit)
        reading = read_active_wip(clone_a, remote="origin", fetch=False)
        assert reading.ledger_unavailable is True


class TestRaces:
    def test_a_lost_local_cas_retries_and_keeps_both_entries(
        self, clone_a: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_cas = active_wip._cas
        raced = {"done": False}

        def racing_cas(repo: Path, new: str, old: str | None) -> bool:
            if not raced["done"]:
                raced["done"] = True
                add_active_wip(repo, "rival", "other", "won the race")
            return real_cas(repo, new, old)

        monkeypatch.setattr(active_wip, "_cas", racing_cas)
        add_active_wip(clone_a, "mine", "s", "r")
        names = {e.branch for e in active_wip_entries(clone_a, remote="origin")}
        assert names == {"rival", "mine"}

    def test_two_clones_racing_an_add_lose_nothing(
        self, clone_a: Path, clone_b: Path, origin: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_push = active_wip._push
        raced = {"done": False}
        calls: list[str] = []

        def racing_push(repo: Path, remote: str, new: str, lease: str | None) -> Any:
            calls.append(new)
            if not raced["done"]:
                raced["done"] = True
                monkeypatch.setattr(active_wip, "_push", real_push)
                add_active_wip(clone_b, "from-b", "seat-b", "pushed first")
                monkeypatch.setattr(active_wip, "_push", racing_push)
            return real_push(repo, remote, new, lease)

        monkeypatch.setattr(active_wip, "_push", racing_push)
        result = add_active_wip(clone_a, "from-a", "seat-a", "second")
        assert result.pushed is True
        assert len(calls) == 2
        assert _origin_branches(origin) == {"from-a", "from-b"}

    def test_a_push_is_never_a_bare_force(
        self, clone_a: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[tuple[str, ...]] = []
        real_run_git = active_wip.run_git

        def spy(repo: Path, *args: str, **kwargs: Any) -> Any:
            seen.append(args)
            return real_run_git(repo, *args, **kwargs)

        monkeypatch.setattr(active_wip, "run_git", spy)
        add_active_wip(clone_a, "feat/x", "s", "r")
        pushes = [args for args in seen if args and args[0] == "push"]
        assert pushes
        for args in pushes:
            assert any(a.startswith(f"--force-with-lease={ACTIVE_WIP_REF}:") for a in args)
            assert "--force" not in args and "-f" not in args


class TestLedgerRefusal:
    def test_none_when_not_ledgered(self, clone_a: Path) -> None:
        assert ledger_refusal(clone_a, "feat/x", remote="origin") is None

    def test_names_the_seat_reason_and_the_way_out(self, clone_a: Path) -> None:
        add_active_wip(clone_a, "feat/x", "seat-1", "release in progress")
        refusal = ledger_refusal(clone_a, "feat/x", remote="origin")
        assert refusal is not None
        assert "seat-1" in refusal
        assert "release in progress" in refusal
        assert "active-wip clear feat/x" in refusal

    def test_other_branches_are_not_refused(self, clone_a: Path) -> None:
        add_active_wip(clone_a, "feat/x", "seat-1", "r")
        assert ledger_refusal(clone_a, "feat/y", remote="origin") is None

    def test_default_remote_comes_from_config(self, clone_a: Path) -> None:
        add_active_wip(clone_a, "feat/x", "seat-1", "r", remote="origin")
        assert ledger_refusal(clone_a, "feat/x") is not None


class TestTwoClones:
    def test_an_entry_added_in_a_is_refused_in_b_after_its_fetch(
        self, clone_a: Path, clone_b: Path
    ) -> None:
        assert ledger_refusal(clone_b, "feat/x", remote="origin") is None
        add_active_wip(clone_a, "feat/x", "seat-a", "live on another machine")
        refusal = ledger_refusal(clone_b, "feat/x", remote="origin")
        assert refusal is not None
        assert "seat-a" in refusal
        clear_active_wip(clone_a, "feat/x", "seat-a")
        assert ledger_refusal(clone_b, "feat/x", remote="origin") is None
