"""The scratch-inventory refresh runs in a short-lived child process (Plan 00648 Task 2.5)."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from tests.load_scaling import scaled_seconds

from claude_code_hooks_daemon.core import scratch_inventory
from claude_code_hooks_daemon.daemon import cli


@pytest.fixture(autouse=True)
def _no_leftover_child() -> None:
    cli._inventory_child = None


def _repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "remote", "add", "origin", "https://example.invalid/r.git"],
        check=True,
    )
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(
        "version: '1.0'\ndaemon:\n  log_level: INFO\n  self_install_mode: true\n",
        encoding="utf-8",
    )
    (tmp_path / "untracked" / "scratch" / "one").mkdir(parents=True)
    (tmp_path / "untracked" / "scratch" / "one" / "f.txt").write_text("x", encoding="utf-8")
    return tmp_path


def test_verb_writes_the_inventory_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    args = argparse.Namespace(project_root=repo)
    assert cli.cmd_scratch_inventory_refresh(args) == 0
    path = repo / "untracked" / scratch_inventory.INVENTORY_FILE
    assert scratch_inventory.read_inventory(path).inventory is not None


def test_verb_failure_exits_non_zero_and_leaves_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)

    def boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("gone")

    monkeypatch.setattr(scratch_inventory, "refresh_inventory", boom)
    assert cli.cmd_scratch_inventory_refresh(argparse.Namespace(project_root=repo)) == 1
    path = repo / "untracked" / scratch_inventory.INVENTORY_FILE
    assert scratch_inventory.read_inventory(path).problem == "missing"


def test_verb_parses_and_has_no_help_line() -> None:
    parser = cli.build_parser()
    parsed = parser.parse_args(["scratch-inventory-refresh"])
    assert parsed.func is cli.cmd_scratch_inventory_refresh
    subparsers = next(
        action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
    )
    help_of = {choice.dest: choice.help for choice in subparsers._choices_actions}
    assert help_of["scratch-inventory-refresh"] == argparse.SUPPRESS
    listing = parser.format_help().split("positional arguments:")[-1]
    assert "scratch-inventory-refresh  " not in listing


def test_a_reaper_that_cannot_start_ends_the_child_and_frees_the_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    popen = MagicMock()
    popen.return_value.poll.return_value = None
    popen.return_value.communicate.return_value = (None, b"")
    monkeypatch.setattr(cli.subprocess, "Popen", popen)

    def refuse(_self: object) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(cli.threading.Thread, "start", refuse)
    with pytest.raises(RuntimeError):
        cli.start_scratch_inventory_refresh(tmp_path)
    popen.return_value.kill.assert_called_once_with()
    popen.return_value.communicate.assert_called_once_with()
    assert cli._inventory_child is None


def test_start_spawns_a_detached_child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    popen = MagicMock()
    popen.return_value.poll.return_value = None
    popen.return_value.communicate.return_value = (None, b"")
    monkeypatch.setattr(cli.subprocess, "Popen", popen)
    result = cli.start_scratch_inventory_refresh(tmp_path)
    assert result is not None
    argv = popen.call_args.args[0]
    assert argv[:4] == [sys.executable, "-P", "-m", cli.DAEMON_CLI_MODULE]
    assert argv[-1] == "scratch-inventory-refresh"
    assert str(tmp_path) in argv
    kwargs = popen.call_args.kwargs
    assert kwargs["cwd"] == tmp_path
    assert kwargs["start_new_session"] is True
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["stdout"] == subprocess.DEVNULL
    assert kwargs["stderr"] == subprocess.PIPE
    assert "shell" not in kwargs


def test_a_failed_child_is_logged_with_its_stderr(caplog: pytest.LogCaptureFixture) -> None:
    child = MagicMock()
    child.communicate.return_value = (None, b"Traceback: boom\n")
    child.returncode = 1
    with caplog.at_level("ERROR"):
        cli._reap_inventory_child(child)
    assert "exited 1" in caplog.text
    assert "Traceback: boom" in caplog.text


def test_a_successful_child_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    child = MagicMock()
    child.communicate.return_value = (None, b"")
    child.returncode = 0
    with caplog.at_level("ERROR"):
        cli._reap_inventory_child(child)
    assert [r for r in caplog.records if r.name == cli.logger.name] == []


def test_start_is_single_flight_while_a_child_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    popen = MagicMock()
    popen.return_value.poll.return_value = None
    popen.return_value.communicate.return_value = (None, b"")
    monkeypatch.setattr(cli.subprocess, "Popen", popen)
    assert cli.start_scratch_inventory_refresh(tmp_path) is not None
    assert cli.start_scratch_inventory_refresh(tmp_path) is None
    assert popen.call_count == 1


def test_start_spawns_again_once_the_child_has_exited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    popen = MagicMock()
    popen.return_value.poll.return_value = 0
    popen.return_value.communicate.return_value = (None, b"")
    monkeypatch.setattr(cli.subprocess, "Popen", popen)
    assert cli.start_scratch_inventory_refresh(tmp_path) is not None
    assert cli.start_scratch_inventory_refresh(tmp_path) is not None
    assert popen.call_count == 2


def test_a_real_child_writes_the_file_and_is_reaped(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    child = cli.start_scratch_inventory_refresh(repo)
    assert child is not None
    child.wait(timeout=scaled_seconds(60))
    assert child.returncode == 0
    path = repo / "untracked" / scratch_inventory.INVENTORY_FILE
    assert scratch_inventory.read_inventory(path).inventory is not None


def test_a_module_in_the_project_root_does_not_shadow_the_childs_imports(
    tmp_path: Path,
) -> None:
    """The child runs with cwd at the project root: a project's own ``json.py`` must not load."""
    repo = _repo(tmp_path)
    (repo / "json.py").write_text("raise SystemExit(97)\n", encoding="utf-8")
    child = cli.start_scratch_inventory_refresh(repo)
    assert child is not None
    child.wait(timeout=scaled_seconds(60))
    assert child.returncode == 0
