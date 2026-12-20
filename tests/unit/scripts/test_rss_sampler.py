"""Plan 00658 Task 1.7: the read-only daemon RSS sampler (``scripts/perf/rss_sampler.py``).

The sampler appends one JSON line per interval from a process's ``/proc``. These tests run
it against a fake ``/proc`` tree with an injected clock, so no daemon is read.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "perf" / "rss_sampler.py"

STATUS = "VmHWM:\t 2000 kB\nVmRSS:\t 1500 kB\nRssAnon:\t 1000 kB\nRssFile:\t 500 kB\nVmSwap:\t 0 kB\nThreads:\t4\n"
SMAPS = "0-1 ---p 0 0:0 0 [rollup]\nRss: 1500 kB\nPss: 1400 kB\nPss_Anon: 900 kB\nAnonymous: 1000 kB\nPrivate_Dirty: 950 kB\n"
IO = "rchar: 10\nwchar: 20\nsyscr: 1\nsyscw: 2\nread_bytes: 0\nwrite_bytes: 4096\ncancelled_write_bytes: 0\n"
STAT = "77 (python) S 1 77 77 0 -1 0 0 0 0 0 100 50 0 0 20 0 4 0 1 2 3\n"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rss_sampler", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    return _load()


@pytest.fixture
def proc(tmp_path: Path) -> Path:
    root = tmp_path / "proc"
    pid_dir = root / "77"
    (pid_dir / "fd").mkdir(parents=True)
    (pid_dir / "fd" / "0").write_text("", encoding="ascii")
    for name, text in (("status", STATUS), ("smaps_rollup", SMAPS), ("io", IO), ("stat", STAT)):
        (pid_dir / name).write_text(text, encoding="ascii")
    return root


class FakeClock:
    """A monotonic clock that advances only when the sampler sleeps."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def wall(self) -> float:
        return 1_765_000_000.0 + self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class TestSample:
    def test_every_field_is_present(self, mod: ModuleType, proc: Path) -> None:
        line = mod.sample(77, proc_root=proc, now=1_765_000_000.0)
        assert line["pid"] == 77
        assert line["status_kib"]["VmRSS"] == 1500
        assert line["smaps_rollup_kib"]["Pss"] == 1400
        assert line["io"]["write_bytes"] == 4096
        assert line["cpu_s"] == pytest.approx(150 / mod.TICK_HZ)
        assert line["fds"] == 1
        assert len(line["loadavg"]) == 3
        assert line["utc"].endswith("+00:00")


class TestRun:
    def test_samples_until_the_duration_runs_out(
        self, mod: ModuleType, proc: Path, tmp_path: Path
    ) -> None:
        out = tmp_path / "out.jsonl"
        clock = FakeClock()
        count = mod.run(
            out,
            77,
            interval=10.0,
            duration=25.0,
            proc_root=proc,
            monotonic=clock.monotonic,
            wall=clock.wall,
            sleep=clock.sleep,
        )
        lines = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
        assert count == 3 == len(lines)
        assert clock.sleeps == [10.0, 10.0]
        assert all("exited" not in line for line in lines)

    def test_a_vanished_process_is_a_named_result(self, mod: ModuleType, tmp_path: Path) -> None:
        got = mod.read_or_exit(77, proc_root=tmp_path / "empty-proc", now=1_000_000.0)
        assert got == mod.ProcessExited(pid=77, epoch=1_000_000.0)
        assert got.to_line() == {"utc": "1970-01-12T13:46:40+00:00", "pid": 77, "exited": True}

    def test_a_live_process_is_sampled(self, mod: ModuleType, proc: Path) -> None:
        got = mod.read_or_exit(77, proc_root=proc, now=1_000_000.0)
        assert not isinstance(got, mod.ProcessExited)
        assert got["pid"] == 77

    def test_a_vanished_process_ends_with_an_exited_line(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        out = tmp_path / "out.jsonl"
        clock = FakeClock()
        count = mod.run(
            out,
            77,
            interval=10.0,
            duration=100.0,
            proc_root=tmp_path / "empty-proc",
            monotonic=clock.monotonic,
            wall=clock.wall,
            sleep=clock.sleep,
        )
        lines = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
        assert count == 1
        assert lines == [{"utc": lines[0]["utc"], "pid": 77, "exited": True}]

    def test_a_process_exiting_mid_read_ends_with_an_exited_line(
        self, mod: ModuleType, proc: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def gone(pid: int, **kwargs: object) -> dict[str, int]:
            raise ProcessLookupError(pid)

        monkeypatch.setattr(mod, "read_io", gone)
        out = tmp_path / "out.jsonl"
        clock = FakeClock()
        count = mod.run(
            out,
            77,
            interval=10.0,
            duration=100.0,
            proc_root=proc,
            monotonic=clock.monotonic,
            wall=clock.wall,
            sleep=clock.sleep,
        )
        lines = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
        assert count == 1
        assert lines[0]["exited"] is True

    def test_appends_to_an_existing_file(self, mod: ModuleType, proc: Path, tmp_path: Path) -> None:
        out = tmp_path / "out.jsonl"
        out.write_text('{"earlier": true}\n', encoding="utf-8")
        clock = FakeClock()
        mod.run(
            out,
            77,
            interval=10.0,
            duration=1.0,
            proc_root=proc,
            monotonic=clock.monotonic,
            wall=clock.wall,
            sleep=clock.sleep,
        )
        assert len(out.read_text(encoding="utf-8").splitlines()) == 2

    @pytest.mark.parametrize(("interval", "duration"), [(0.0, 10.0), (10.0, 0.0), (-1.0, 5.0)])
    def test_non_positive_timing_is_refused(
        self, mod: ModuleType, proc: Path, tmp_path: Path, interval: float, duration: float
    ) -> None:
        with pytest.raises(ValueError, match="positive"):
            mod.run(tmp_path / "o.jsonl", 77, interval=interval, duration=duration, proc_root=proc)


class TestResolvePid:
    def test_an_explicit_pid_wins(self, mod: ModuleType, tmp_path: Path) -> None:
        assert mod.resolve_pid(5, None, tmp_path / "nowhere.pid") == 5

    def test_reads_the_pid_file(self, mod: ModuleType, tmp_path: Path) -> None:
        pid_file = tmp_path / "daemon-host.pid"
        pid_file.write_text("3037166\n", encoding="ascii")
        assert mod.resolve_pid(None, pid_file, tmp_path / "unused.pid") == 3037166

    def test_falls_back_to_the_default_pid_file(self, mod: ModuleType, tmp_path: Path) -> None:
        default = tmp_path / "default.pid"
        default.write_text("42", encoding="ascii")
        assert mod.resolve_pid(None, None, default) == 42

    def test_a_garbled_pid_file_fails_loudly(self, mod: ModuleType, tmp_path: Path) -> None:
        pid_file = tmp_path / "daemon.pid"
        pid_file.write_text("not-a-pid", encoding="ascii")
        with pytest.raises(ValueError, match="daemon.pid"):
            mod.resolve_pid(None, pid_file, pid_file)


class TestDefaultPidFile:
    def test_names_the_project_untracked_pid(self, mod: ModuleType) -> None:
        got = mod.default_pid_file(Path("/workspace"), "Host A")
        assert got == Path("/workspace/untracked/daemon-host-a.pid")


class TestMainCheckout:
    def test_a_worktree_resolves_to_its_main_checkout(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        main = tmp_path / "main"
        main.mkdir()
        env = {
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "PATH": "/usr/bin:/bin",
        }
        for argv in (
            ["init", "-q", "-b", "main"],
            [
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@t",
                "commit",
                "-q",
                "--allow-empty",
                "-m",
                "x",
            ],
            ["worktree", "add", "-q", str(tmp_path / "wt"), "-b", "wt"],
        ):
            subprocess.run(["git", "-C", str(main), *argv], check=True, env=env)
        assert mod.main_checkout(tmp_path / "wt") == main.resolve()
