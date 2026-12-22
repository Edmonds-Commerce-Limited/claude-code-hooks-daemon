"""``scratch-sweep held`` and ``restore-held``, and the held share in the sweep report (#1060, S1).

The hold store has no delete verb: these two are its whole command-line surface.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.scratch_hold_store import HoldLimits, HoldStore
from claude_code_hooks_daemon.daemon.cli import build_parser, cmd_scratch_sweep

NOW = 1_800_000_000.0


def _args(repo: Path, action: str | None, **extra: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "project_root": repo,
        "scratch_action": action,
        "root": None,
        "json": False,
        "held_json": False,
        "hold_id": None,
        "restore_to": None,
        "budget_seconds": 5.0,
        "max_inodes": 1000,
    }
    values.update(extra)
    return argparse.Namespace(**values)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    (tmp_path / ".claude" / "hooks-daemon").mkdir(parents=True)
    (tmp_path / "untracked" / "scratch").mkdir(parents=True)
    return tmp_path


def _store(repo: Path, ids: int = 2000, size: int = 2 * 1024**3) -> HoldStore:
    return HoldStore(repo / "untracked" / "scratch-held", HoldLimits(ids, size))


def _hold(repo: Path, name: str = "note", body: str = "hello") -> str:
    entry = repo / "untracked" / "scratch" / name
    entry.mkdir()
    (entry / "a.txt").write_text(body)
    return _store(repo).hold(repo / "untracked" / "scratch", name, now=NOW).hold_id


class TestParser:
    def test_held_parses(self) -> None:
        args = build_parser().parse_args(["scratch-sweep", "held", "--json"])
        assert args.scratch_action == "held"
        assert args.held_json is True

    def test_restore_held_parses_with_and_without_a_destination(self) -> None:
        plain = build_parser().parse_args(["scratch-sweep", "restore-held", "h-1"])
        assert (plain.scratch_action, plain.hold_id, plain.restore_to) == (
            "restore-held",
            "h-1",
            None,
        )
        moved = build_parser().parse_args(["scratch-sweep", "restore-held", "h-1", "--to", "/x/y"])
        assert moved.restore_to == "/x/y"

    @pytest.mark.parametrize("verb", ["delete-held", "purge-held", "drop-held", "forget-held"])
    def test_there_is_no_delete_verb(self, verb: str) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["scratch-sweep", verb, "h-1"])


class TestHeld:
    def test_no_store_says_so_and_creates_nothing(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_scratch_sweep(_args(repo, "held")) == 0
        assert "no hold store" in capsys.readouterr().out
        assert not (repo / "untracked" / "scratch-held").exists()

    def test_lists_count_bytes_oldest_limits_and_each_record(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        hold_id = _hold(repo)
        assert cmd_scratch_sweep(_args(repo, "held")) == 0
        out = capsys.readouterr().out
        assert "held: 1 ids / 5 bytes (limits 2000 ids / 2147483648 bytes)" in out
        assert "oldest held: 2027-01-15T08:00:00Z" in out
        assert hold_id in out
        assert "held" in out.split(hold_id)[1]
        assert str(repo / "untracked" / "scratch") in out
        assert "note" in out
        assert "restore-held" not in out

    def test_a_full_store_names_the_held_share_and_the_route(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _hold(repo)
        # A project config makes the CLI resolve the project through git: it needs a real repo.
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(
            ["git", "-C", str(repo), "remote", "add", "origin", "https://example.invalid/x.git"],
            check=True,
        )
        (repo / ".claude" / "hooks-daemon.yaml").write_text("scratch:\n  hold_max_ids: 1\n")
        assert cmd_scratch_sweep(_args(repo, "held")) == 0
        out = capsys.readouterr().out
        assert "STORE FULL" in out
        assert "scratch-sweep restore-held <id>" in out
        assert "nothing expires held content" in out
        assert "not counted in the scratch cap" in out

    def test_json_carries_the_share_and_the_records(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        hold_id = _hold(repo)
        assert cmd_scratch_sweep(_args(repo, "held", held_json=True)) == 0
        document = json.loads(capsys.readouterr().out)
        assert document["count"] == 1
        assert document["bytes"] == 5
        assert document["limits"] == {"max_ids": 2000, "max_bytes": 2 * 1024**3}
        assert document["full"] is False
        (record,) = document["records"]
        assert record["id"] == hold_id
        assert record["state"] == "held"
        assert record["origin_dir"] == str(repo / "untracked" / "scratch")

    def test_a_torn_record_is_listed_with_its_content_and_the_flag_it_needs(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        hold_id = _hold(repo)
        (repo / "untracked" / "scratch-held" / hold_id / "record.json").write_text("{not json")
        assert cmd_scratch_sweep(_args(repo, "held")) == 0
        out = capsys.readouterr().out
        assert hold_id in out
        assert "torn" in out
        assert "--to" in out
        assert str(repo / "untracked" / "scratch-held" / hold_id / "content") in out


class TestRestoreHeld:
    def test_restores_to_the_origin(self, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
        hold_id = _hold(repo)
        assert cmd_scratch_sweep(_args(repo, "restore-held", hold_id=hold_id)) == 0
        assert (repo / "untracked" / "scratch" / "note" / "a.txt").read_text() == "hello"
        assert str(repo / "untracked" / "scratch" / "note") in capsys.readouterr().out

    def test_restores_to_an_explicit_path(self, repo: Path) -> None:
        hold_id = _hold(repo)
        target = repo / "elsewhere"
        target.mkdir()
        args = _args(repo, "restore-held", hold_id=hold_id, restore_to=str(target / "back"))
        assert cmd_scratch_sweep(args) == 0
        assert (target / "back" / "a.txt").read_text() == "hello"

    def test_a_torn_record_needs_to_and_then_restores(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        hold_id = _hold(repo)
        (repo / "untracked" / "scratch-held" / hold_id / "record.json").write_text("{not json")
        assert cmd_scratch_sweep(_args(repo, "restore-held", hold_id=hold_id)) == 1
        assert "--to" in capsys.readouterr().err
        target = repo / "back"
        args = _args(repo, "restore-held", hold_id=hold_id, restore_to=str(target))
        assert cmd_scratch_sweep(args) == 0
        assert (target / "a.txt").read_text() == "hello"

    def test_an_existing_destination_is_refused_and_nothing_moves(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        hold_id = _hold(repo)
        (repo / "untracked" / "scratch" / "note").mkdir()
        assert cmd_scratch_sweep(_args(repo, "restore-held", hold_id=hold_id)) == 1
        assert "exists" in capsys.readouterr().err
        content = repo / "untracked" / "scratch-held" / hold_id / "content" / "a.txt"
        assert content.read_text() == "hello"

    def test_an_unknown_id_is_refused(self, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
        _hold(repo)
        assert cmd_scratch_sweep(_args(repo, "restore-held", hold_id="h-nope")) == 1
        assert "unknown" in capsys.readouterr().err

    def test_no_store_is_refused_and_not_created(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_scratch_sweep(_args(repo, "restore-held", hold_id="h-1")) == 1
        assert "no hold store" in capsys.readouterr().err
        assert not (repo / "untracked" / "scratch-held").exists()


class TestHeldStatesListed:
    def _set_state(self, repo: Path, hold_id: str, **fields: object) -> None:
        path = repo / "untracked" / "scratch-held" / hold_id / "record.json"
        data = json.loads(path.read_text())
        data.update(fields)
        path.write_text(json.dumps(data))

    def test_a_contested_record_is_listed_with_its_state(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        hold_id = _hold(repo)
        self._set_state(repo, hold_id, state="contested")
        assert cmd_scratch_sweep(_args(repo, "held")) == 0
        out = capsys.readouterr().out
        assert "held: 1 ids / 5 bytes" in out
        assert "contested" in out.split(hold_id)[1].split("\n")[0]

    def test_a_restoring_record_is_listed_with_its_state(
        self,
        repo: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        hold_id = _hold(repo)
        self._set_state(
            repo,
            hold_id,
            state="restoring",
            restoring_to=str(repo / "untracked" / "scratch" / "note"),
        )
        # A listing settles a record left in flight; this pins how one still in flight reads.
        monkeypatch.setattr(HoldStore, "_reconcile", lambda self: None)
        assert cmd_scratch_sweep(_args(repo, "held")) == 0
        out = capsys.readouterr().out
        assert "restoring" in out.split(hold_id)[1].split("\n")[0]


class TestHeldShareInTheSweepReport:
    def test_the_dry_run_shows_the_held_share_beside_the_cap(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _hold(repo)
        assert cmd_scratch_sweep(_args(repo, None)) == 0
        out = capsys.readouterr().out
        assert "held: 1 ids / 5 bytes (limits 2000 ids / 2147483648 bytes)" in out
        assert "not counted in the scratch cap" in out

    def test_the_dry_run_without_a_store_adds_no_held_line(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert cmd_scratch_sweep(_args(repo, None)) == 0
        assert "Held scratch" not in capsys.readouterr().out

    def test_the_json_report_carries_the_held_share(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _hold(repo)
        assert cmd_scratch_sweep(_args(repo, None, json=True)) == 0
        document = json.loads(capsys.readouterr().out)
        assert document["held"]["count"] == 1
        assert document["held"]["bytes"] == 5
        assert document["held"]["limits"] == {"max_ids": 2000, "max_bytes": 2 * 1024**3}
