"""Plan 00648 Task 1.3 - ``status`` reports the daemon's resident memory and its peak."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.daemon.cli import cmd_status
from claude_code_hooks_daemon.daemon.process_memory import (
    MEMORY_UNAVAILABLE_LINE,
    ProcessMemory,
    memory_status_line,
    parse_proc_status_memory,
    read_process_memory,
)

_NORMAL = (
    "Name:\tpython\nVmPeak:\t  900000 kB\nVmHWM:\t  350208 kB\nVmRSS:\t  216064 kB\nThreads:\t4\n"
)


class TestParseProcStatusMemory:
    def test_normal_file_yields_rss_and_peak(self) -> None:
        assert parse_proc_status_memory(_NORMAL) == ProcessMemory(
            rss_kib=216064, peak_rss_kib=350208
        )

    def test_missing_peak_field_is_none(self) -> None:
        assert parse_proc_status_memory("VmRSS:\t100 kB\n") is None

    def test_missing_rss_field_is_none(self) -> None:
        assert parse_proc_status_memory("VmHWM:\t100 kB\n") is None

    def test_junk_value_is_none(self) -> None:
        assert parse_proc_status_memory("VmRSS:\tlots kB\nVmHWM:\t5 kB\n") is None

    def test_junk_text_is_none(self) -> None:
        assert parse_proc_status_memory("not a proc status file\n\x00\x01") is None

    def test_empty_string_is_none(self) -> None:
        assert parse_proc_status_memory("") is None


class TestProcessMemoryFormatting:
    def test_mib_rendering(self) -> None:
        memory = ProcessMemory(rss_kib=216064, peak_rss_kib=350208)
        assert memory.rss_mib == 211
        assert memory.peak_rss_mib == 342

    def test_mib_rounds_down(self) -> None:
        memory = ProcessMemory(rss_kib=1535, peak_rss_kib=1023)
        assert memory.rss_mib == 1
        assert memory.peak_rss_mib == 0


class TestReadProcessMemory:
    def test_reads_a_proc_style_tree(self, tmp_path: Path) -> None:
        (tmp_path / "42").mkdir()
        (tmp_path / "42" / "status").write_text(_NORMAL)
        assert read_process_memory(42, proc_root=tmp_path) == ProcessMemory(216064, 350208)

    def test_missing_pid_is_none(self, tmp_path: Path) -> None:
        assert read_process_memory(42, proc_root=tmp_path) is None

    def test_reads_this_process(self) -> None:
        if not Path("/proc/self/status").exists():
            pytest.skip("no /proc on this platform")
        memory = read_process_memory(os.getpid())
        assert memory is not None
        assert memory.rss_kib > 0


class TestMemoryStatusLine:
    def test_present(self, tmp_path: Path) -> None:
        (tmp_path / "42").mkdir()
        (tmp_path / "42" / "status").write_text(_NORMAL)
        assert memory_status_line(42, proc_root=tmp_path) == "Memory: 211 MiB RSS (peak 342 MiB)"

    def test_unavailable(self, tmp_path: Path) -> None:
        assert memory_status_line(42, proc_root=tmp_path) == MEMORY_UNAVAILABLE_LINE


@pytest.fixture(autouse=True)
def _mock_git_checks(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        "claude_code_hooks_daemon.core.project_context.ProjectContext._get_git_repo_name",
        lambda project_root: "test-repo",
    )
    monkeypatch.setattr(
        "claude_code_hooks_daemon.core.project_context.ProjectContext._get_git_toplevel",
        lambda project_root: project_root,
    )
    ProjectContext._initialized = False


class TestStatusVerbPrintsMemory:
    def _run(self, tmp_path: Path, capsys: Any, memory_line: str) -> str:
        untracked = tmp_path / ".claude" / "hooks-daemon" / "untracked" / "venv"
        untracked.mkdir(parents=True)
        socket_path = untracked / "socket"
        socket_path.touch()
        (tmp_path / ".claude" / "hooks-daemon.yaml").write_text(
            "version: '1.0'\ndaemon:\n  log_level: INFO\n"
        )
        with (
            patch("claude_code_hooks_daemon.daemon.cli.read_pid_file", return_value=12345),
            patch("claude_code_hooks_daemon.daemon.cli.get_socket_path", return_value=socket_path),
            patch(
                "claude_code_hooks_daemon.daemon.cli.memory_status_line",
                return_value=memory_line,
            ) as line,
        ):
            cmd_status(argparse.Namespace(project_root=tmp_path))
        line.assert_called_once_with(12345)
        return str(capsys.readouterr().out)

    def test_running_status_shows_the_memory_line(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        out = self._run(tmp_path, capsys, "Memory: 211 MiB RSS (peak 342 MiB)")
        assert "Memory: 211 MiB RSS (peak 342 MiB)" in out

    def test_running_status_shows_unavailable(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        out = self._run(tmp_path, capsys, "Memory: unavailable")
        assert "Memory: unavailable" in out

    def test_memory_line_sits_between_pid_and_socket(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        out = self._run(tmp_path, capsys, "Memory: 1 MiB RSS (peak 2 MiB)")
        starts = [line.split(":", 1)[0] for line in out.splitlines()]
        assert starts.index("PID") < starts.index("Memory") < starts.index("Socket")
