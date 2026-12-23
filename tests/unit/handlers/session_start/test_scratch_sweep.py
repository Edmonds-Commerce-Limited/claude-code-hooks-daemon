"""Tests for the scratch_sweep SessionStart handler (Plan 00627 Task 4.1; Plan 00665 TTL layout).

The session directory is ``ttl-24h/<unix>-s-<YYYYMMDD>-<session id>`` in the scratch root the
checkout resolves to (the main tree's when S1 proves it), and the start announces the migration
date (DESIGN-scratch-ttl.md 8.02 and 8.07).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.constants import HandlerID, Priority
from claude_code_hooks_daemon.core.scratch_ttl_runner import RECORD_NAME, SIGHTINGS_NAME
from claude_code_hooks_daemon.handlers.session_start import scratch_sweep as module
from claude_code_hooks_daemon.handlers.session_start.scratch_sweep import ScratchSweepHandler

SID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


def find_session_dir(root: Path, session_id: str) -> Path | None:
    """The one ``ttl-24h/<unix>-s-<day>-<session id>`` directory under ``root``, else None."""
    found = sorted((root / "ttl-24h").glob(f"[0-9]*-s-[0-9]*-{session_id}"))
    assert len(found) <= 1
    return found[0] if found else None


@pytest.fixture
def handler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ScratchSweepHandler:
    instance = ScratchSweepHandler()
    monkeypatch.setattr(instance, "_get_project_root", lambda: tmp_path)
    return instance


def _input(tmp_path: Path, **extra: Any) -> dict[str, Any]:
    return {
        "hook_event_name": "SessionStart",
        "session_id": SID,
        "source": "startup",
        "cwd": str(tmp_path),
        **extra,
    }


class TestIdentity:
    def test_id_priority_and_non_terminal(self) -> None:
        instance = ScratchSweepHandler()
        assert instance.name == HandlerID.SCRATCH_SWEEP.display_name
        assert instance.priority == Priority.SCRATCH_SWEEP
        assert not instance.terminal

    @pytest.mark.parametrize("source", ["startup", "resume", "compact", "clear"])
    def test_matches_every_source(self, handler: ScratchSweepHandler, source: str) -> None:
        assert handler.matches({"session_id": SID, "source": source})


class TestCreates:
    def test_creates_and_announces(self, handler: ScratchSweepHandler, tmp_path: Path) -> None:
        result = handler.handle(_input(tmp_path))
        session = find_session_dir(tmp_path / "untracked" / "scratch", SID)
        assert session is not None
        text = "\n".join(result.context)
        assert "your scratch directory" in text.lower()
        assert str(session) in text
        assert "scratch new <name> --ttl <1m|5m|60m|24h>" in text
        assert "--purpose" not in text
        assert (tmp_path / "untracked" / ".gitignore").is_file()

    def test_second_start_reuses_it(self, handler: ScratchSweepHandler, tmp_path: Path) -> None:
        handler.handle(_input(tmp_path))
        first = find_session_dir(tmp_path / "untracked" / "scratch", SID)
        result = handler.handle(_input(tmp_path, source="compact"))
        assert str(first) in "\n".join(result.context)
        assert [p.name for p in (tmp_path / "untracked" / "scratch").iterdir()] == ["ttl-24h"]
        assert len(list((tmp_path / "untracked" / "scratch" / "ttl-24h").iterdir())) == 1

    def test_the_start_announces_the_migration_date_and_records_it(
        self, handler: ScratchSweepHandler, tmp_path: Path
    ) -> None:
        result = handler.handle(_input(tmp_path))
        assert "Scratch migration is set for" in "\n".join(result.context)
        assert (tmp_path / "untracked" / RECORD_NAME).is_file()

    def test_the_starting_session_is_recorded_as_seen_so_its_old_directory_is_spared(
        self, handler: ScratchSweepHandler, tmp_path: Path
    ) -> None:
        handler.handle(_input(tmp_path))
        seen = json.loads((tmp_path / "untracked" / SIGHTINGS_NAME).read_text(encoding="utf-8"))
        assert list(seen) == [SID]

    def test_a_session_in_a_linked_worktree_gets_its_directory_in_the_main_scratch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import subprocess

        main = tmp_path / "main"
        git = ["git", "-c", "user.email=t@example.com", "-c", "user.name=t"]
        subprocess.run([*git, "init", "-q", str(main)], check=True)
        subprocess.run(
            [*git, "-C", str(main), "commit", "-q", "--allow-empty", "-m", "r"], check=True
        )
        linked = tmp_path / "linked"
        subprocess.run(
            [*git, "-C", str(main), "worktree", "add", "-q", "-b", "side", str(linked)],
            check=True,
        )
        instance = ScratchSweepHandler()
        monkeypatch.setattr(instance, "_get_project_root", lambda: linked)

        result = instance.handle(_input(linked))

        session = find_session_dir(main / "untracked" / "scratch", SID)
        assert session is not None
        assert str(session) in "\n".join(result.context)
        assert not (linked / "untracked" / "scratch").exists()

    @pytest.mark.parametrize("bad", [None, "", "../../x", 42])
    def test_unusable_session_id_is_silent(
        self, handler: ScratchSweepHandler, tmp_path: Path, bad: object
    ) -> None:
        result = handler.handle(_input(tmp_path, session_id=bad))
        assert result.context == []
        assert not (tmp_path / "untracked" / "scratch").exists()


class TestFailure:
    def test_eacces_is_an_advisory_not_a_raise(
        self, handler: ScratchSweepHandler, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def denied(*_args: object, **_kwargs: object) -> None:
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(Path, "mkdir", denied)
        result = handler.handle(_input(tmp_path))
        text = "\n".join(result.context)
        assert "not created" in text
        assert "PermissionError" in text

    @pytest.mark.parametrize(
        "cwd", ["bad\x00cwd", 7, ["a"], "", "relative/dir", "/no/such/dir/at/all"]
    )
    def test_odd_cwd_never_raises(
        self, handler: ScratchSweepHandler, tmp_path: Path, cwd: object
    ) -> None:
        result = handler.handle(_input(tmp_path, cwd=cwd))
        assert find_session_dir(tmp_path / "untracked" / "scratch", SID) is not None
        assert "your scratch directory" in "\n".join(result.context).lower()

    @pytest.mark.parametrize("link", ["untracked", "untracked/scratch"])
    def test_a_symlinked_root_is_never_followed_outside(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, link: str
    ) -> None:
        project = tmp_path / "project"
        outside = tmp_path / "outside"
        outside.mkdir()
        (project / link).parent.mkdir(parents=True, exist_ok=True)
        (project / link).symlink_to(outside, target_is_directory=True)
        instance = ScratchSweepHandler()
        monkeypatch.setattr(instance, "_get_project_root", lambda: project)
        result = instance.handle(_input(project))
        assert list(outside.rglob("*s-*")) == []
        assert "not created" in "\n".join(result.context)

    @pytest.mark.parametrize(
        "payload",
        [
            '{"schema": 1, "archives": [{"expires_at": "soon"}]}',
            '{"schema": 1, "entries": [null]}',
            "[]",
            "\xff\xfe",
        ],
    )
    def test_a_malformed_inventory_is_reported_not_raised(
        self, handler: ScratchSweepHandler, tmp_path: Path, payload: str
    ) -> None:
        (tmp_path / "untracked").mkdir()
        (tmp_path / "untracked" / "scratch-inventory.json").write_text(payload, encoding="utf-8")
        result = handler.handle(_input(tmp_path))
        assert "inventory" in "\n".join(result.context).lower()
        assert handler.verify_still_needed() is False

    def test_an_unparseable_config_falls_back_to_default_caps(
        self, handler: ScratchSweepHandler, tmp_path: Path
    ) -> None:
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "hooks-daemon.yaml").write_text("scratch: [:\n", encoding="utf-8")
        result = handler.handle(_input(tmp_path))
        assert "your scratch directory" in "\n".join(result.context).lower()

    def test_ignore_file_failure_is_an_advisory(
        self, handler: ScratchSweepHandler, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def denied(_root: Path) -> bool:
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(module, "ensure_scratch_dir", denied)
        result = handler.handle(_input(tmp_path))
        assert "not created" in "\n".join(result.context)
