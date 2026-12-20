"""Plan 00658 Task 1.7: the checked per-call bench (``scripts/perf/percall_bench.py``).

The bench starts its own daemon, sends the standard payloads and reads the daemon's ``/proc``
around each call. These tests pin what decides a result without any daemon: the response
checks, the start-output parsing, the settle rule, the summary a run is reduced to, and the
comparison with ``CLAUDE/Performance/daemon-budget.json``.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "perf" / "percall_bench.py"
BUDGET_FILE = REPO_ROOT / "CLAUDE" / "Performance" / "daemon-budget.json"
README = REPO_ROOT / "CLAUDE" / "Performance" / "README.md"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("percall_bench", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    return _load()


ALLOW_CONTEXT = b'{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "x"}}'
DENY = (
    b'{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",'
    b' "permissionDecisionReason": "BLOCKED [R-GIT-RESET-HARD]"}}'
)


class TestCheckResponse:
    def test_an_empty_reply_passes_for_read(self, mod: ModuleType) -> None:
        assert mod.check_response("read", b"{}").ok

    def test_context_passes_for_bash(self, mod: ModuleType) -> None:
        assert mod.check_response("bash", ALLOW_CONTEXT).ok

    def test_the_control_must_deny_with_its_rule(self, mod: ModuleType) -> None:
        assert mod.check_response("deny_control", DENY).ok
        wrong_rule = DENY.replace(b"R-GIT-RESET-HARD", b"R-OTHER")
        assert not mod.check_response("deny_control", wrong_rule).ok

    def test_an_allow_fails_the_control(self, mod: ModuleType) -> None:
        got = mod.check_response("deny_control", b"{}")
        assert not got.ok
        assert "allow-empty" in got.why

    def test_a_deny_fails_an_allow_payload(self, mod: ModuleType) -> None:
        assert not mod.check_response("bash", DENY).ok

    def test_garbage_fails(self, mod: ModuleType) -> None:
        got = mod.check_response("read", b"<html>")
        assert not got.ok
        assert got.verdict == "unparseable"

    def test_a_reply_for_another_event_fails(self, mod: ModuleType) -> None:
        raw = b'{"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "x"}}'
        got = mod.check_response("bash", raw)
        assert not got.ok
        assert "hookEventName" in got.why

    def test_an_unknown_payload_kind_raises(self, mod: ModuleType) -> None:
        with pytest.raises(KeyError):
            mod.check_response("nope", b"{}")


class TestParseStartPid:
    def test_reads_the_pid(self, mod: ModuleType) -> None:
        assert mod.parse_start_pid("Daemon started successfully (PID: 31337)\n") == 31337

    def test_no_pid_raises(self, mod: ModuleType) -> None:
        with pytest.raises(RuntimeError, match="PID"):
            mod.parse_start_pid("Daemon failed to start\n")

    def test_the_reuse_branch_is_refused(self, mod: ModuleType) -> None:
        with pytest.raises(RuntimeError, match="already running"):
            mod.parse_start_pid("Daemon already running (PID: 3037166)\n")

    def test_a_bare_pid_without_the_success_line_is_refused(self, mod: ModuleType) -> None:
        with pytest.raises(RuntimeError, match="started successfully"):
            mod.parse_start_pid("Something (PID: 42)\n")


# ---------------------------------------------------------------- lifecycle fakes
STAT_TEMPLATE = "{pid} (python) S 1 {pid} {pid} 0 -1 0 0 0 0 0 {ut} 0 0 0 20 0 3 0 {start} 1 2\n"


def _proc_entry(root: Path, pid: int, *, start: int = 777, ut: int = 100) -> Path:
    pid_dir = root / str(pid)
    (pid_dir / "fd").mkdir(parents=True, exist_ok=True)
    (pid_dir / "stat").write_text(STAT_TEMPLATE.format(pid=pid, ut=ut, start=start), "ascii")
    (pid_dir / "status").write_text("VmRSS:\t 1000 kB\nVmHWM:\t 1000 kB\n", "ascii")
    (pid_dir / "io").write_text(
        "rchar: 10\nwchar: 10\nsyscr: 1\nsyscw: 1\nread_bytes: 0\nwrite_bytes: 0\n"
        "cancelled_write_bytes: 0\n",
        "ascii",
    )
    return pid_dir


class FakeCli:
    """Records ``cli`` commands and returns canned output."""

    def __init__(self, outputs: dict[str, str], on_stop: Any = None) -> None:
        self.outputs = outputs
        self.calls: list[str] = []
        self.on_stop = on_stop

    def __call__(self, python: str, project: Path, command: str, timeout: float) -> Any:
        self.calls.append(command)
        if command == "stop" and self.on_stop is not None:
            self.on_stop()
        return subprocess.CompletedProcess([], 0, self.outputs.get(command, ""), "")


class TestRefuseExistingDaemon:
    def test_a_pid_file_is_refused(self, mod: ModuleType, tmp_path: Path) -> None:
        (tmp_path / "untracked").mkdir()
        (tmp_path / "untracked" / "daemon-host.pid").write_text("3037166", "ascii")
        with pytest.raises(RuntimeError, match="daemon-host.pid"):
            mod.refuse_existing_daemon(tmp_path, [tmp_path / "none.sock"])

    def test_a_live_socket_is_refused(self, mod: ModuleType, tmp_path: Path) -> None:
        path = tmp_path / "live.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(path))
            server.listen(1)
            with pytest.raises(RuntimeError, match="live.sock"):
                mod.refuse_existing_daemon(tmp_path, [path])

    def test_a_stale_socket_file_and_no_pid_file_pass(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        path = tmp_path / "stale.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(path))
        mod.refuse_existing_daemon(tmp_path, [path, tmp_path / "absent.sock"])


class TestReadStat:
    """A PID with no process is a named result, never None standing in for it."""

    def test_a_live_process_gives_its_fields(self, mod: ModuleType, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _proc_entry(proc, 4242, start=999)
        fields = mod.read_stat(4242, proc)
        assert not isinstance(fields, mod.ProcessGone)
        assert int(fields[mod._STAT_STARTTIME]) == 999

    def test_a_pid_with_no_process_is_gone(self, mod: ModuleType, tmp_path: Path) -> None:
        assert mod.read_stat(4242, tmp_path / "proc") == mod.ProcessGone(pid=4242)

    def test_a_gone_process_is_not_the_one_this_run_started(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        daemon = mod.StartedDaemon(pid=4242, pgid=4242, start_ticks=777)
        assert mod.is_same_process(daemon, tmp_path / "proc") is False

    def test_a_started_pid_already_gone_is_refused(self, mod: ModuleType, tmp_path: Path) -> None:
        cli = FakeCli({"start": "Daemon started successfully (PID: 4242)\n"})
        with pytest.raises(RuntimeError, match=r"PID 4242\) is not running"):
            mod.start_daemon("py", tmp_path, cli=cli, proc_root=tmp_path / "proc")


class TestStartDaemon:
    def test_the_reuse_branch_never_yields_a_daemon(self, mod: ModuleType, tmp_path: Path) -> None:
        cli = FakeCli({"start": "Daemon already running (PID: 3037166)\n"})
        with pytest.raises(RuntimeError, match="already running"):
            mod.start_daemon("py", tmp_path, cli=cli, proc_root=tmp_path / "proc")
        assert cli.calls == ["start"]

    def test_a_started_daemon_records_its_identity(self, mod: ModuleType, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _proc_entry(proc, 4242, start=999)
        cli = FakeCli({"start": "Daemon started successfully (PID: 4242)\n"})
        daemon, _ = mod.start_daemon("py", tmp_path, cli=cli, proc_root=proc)
        assert daemon.pid == 4242
        assert daemon.start_ticks == 999


class TestStopDaemon:
    def test_a_clean_stop_needs_no_signal(self, mod: ModuleType, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        pid_dir = _proc_entry(proc, 4242)
        daemon = mod.StartedDaemon(pid=4242, pgid=4242, start_ticks=777)
        cli = FakeCli({"stop": "Daemon stopped\n"}, on_stop=lambda: shutil.rmtree(pid_dir))
        signals: list[int] = []
        got = mod.stop_daemon(
            "py",
            tmp_path,
            daemon,
            cli=cli,
            proc_root=proc,
            killpg=lambda pgid, sig: signals.append(pgid),
            sleep=lambda s: None,
        )
        assert got["gone"] is True
        assert got["needed_killpg"] is False
        assert signals == []

    def test_a_daemon_that_ignores_stop_gets_its_own_group_signalled(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        proc = tmp_path / "proc"
        _proc_entry(proc, 4242)
        daemon = mod.StartedDaemon(pid=4242, pgid=4243, start_ticks=777)
        signals: list[int] = []
        got = mod.stop_daemon(
            "py",
            tmp_path,
            daemon,
            cli=FakeCli({}),
            proc_root=proc,
            killpg=lambda pgid, sig: signals.append(pgid),
            sleep=lambda s: None,
        )
        assert signals == [4243]
        assert got["gone"] is False

    def test_a_reused_pid_is_never_signalled(self, mod: ModuleType, tmp_path: Path) -> None:
        proc = tmp_path / "proc"
        _proc_entry(proc, 4242, start=5555)
        daemon = mod.StartedDaemon(pid=4242, pgid=4242, start_ticks=777)
        cli = FakeCli({})
        signals: list[int] = []
        got = mod.stop_daemon(
            "py",
            tmp_path,
            daemon,
            cli=cli,
            proc_root=proc,
            killpg=lambda pgid, sig: signals.append(pgid),
            sleep=lambda s: None,
        )
        assert cli.calls == []
        assert signals == []
        assert got["gone"] is True


class TestOneCall:
    def test_reads_the_started_daemon_around_the_call(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        proc = tmp_path / "proc"
        pid_dir = _proc_entry(proc, 4242)
        daemon = mod.StartedDaemon(pid=4242, pgid=4242, start_ticks=777)

        def send(body: bytes) -> tuple[float, bytes]:
            (pid_dir / "stat").write_text(STAT_TEMPLATE.format(pid=4242, ut=103, start=777))
            return 2.5, b"{}"

        row, raw = mod.one_call(daemon, send, b"x", proc_root=proc, tick_hz=100)
        assert raw == b"{}"
        assert (pid_dir / "clear_refs").read_text() == "5"
        assert row["wall_ms"] == 2.5
        assert row["server_cpu_ms"] == pytest.approx(30.0)
        assert row["peak_rss_delta_kib"] == 0.0

    def test_refuses_a_process_that_is_not_the_one_started(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        proc = tmp_path / "proc"
        pid_dir = _proc_entry(proc, 4242, start=5555)
        daemon = mod.StartedDaemon(pid=4242, pgid=4242, start_ticks=777)
        with pytest.raises(RuntimeError, match="not the daemon this run started"):
            mod.one_call(daemon, lambda b: (1.0, b"{}"), b"x", proc_root=proc)
        assert not (pid_dir / "clear_refs").exists()


class TestFindSocket:
    def test_the_events_dir_override_wins(self, mod: ModuleType, tmp_path: Path) -> None:
        env = {"HOOKS_DAEMON_EVENTS_DIR": "/run/x/events-h"}
        assert (
            mod.find_socket(tmp_path, env=env, hostname="h") == "/run/x/events-h/pre-tool-use.sock"
        )

    def test_the_project_events_dir(self, mod: ModuleType, tmp_path: Path) -> None:
        (tmp_path / "untracked" / "events-h").mkdir(parents=True)
        got = mod.find_socket(tmp_path, env={}, hostname="h")
        assert got == str(tmp_path / "untracked" / "events-h" / "pre-tool-use.sock")

    def test_a_location_file_redirects(self, mod: ModuleType, tmp_path: Path) -> None:
        (tmp_path / "untracked").mkdir()
        (tmp_path / "untracked" / "events-h.location").write_text("v1\n/tmp/elsewhere\n")
        got = mod.find_socket(tmp_path, env={}, hostname="h")
        assert got == "/tmp/elsewhere/pre-tool-use.sock"


class TestExitCode:
    def test_valid_and_stopped_is_zero(self, mod: ModuleType) -> None:
        assert mod.exit_code({"valid": True, "stop": {"gone": True}}) == 0

    def test_a_daemon_left_running_is_non_zero(self, mod: ModuleType) -> None:
        assert mod.exit_code({"valid": True, "stop": {"gone": False}}) == 1

    def test_an_invalid_run_is_non_zero(self, mod: ModuleType) -> None:
        assert mod.exit_code({"valid": False, "stop": {"gone": True}}) == 1

    def test_a_run_that_never_got_to_stop_is_non_zero(self, mod: ModuleType) -> None:
        assert mod.exit_code({"valid": True}) == 1


class TestIsQuiet:
    def test_small_moves_are_quiet(self, mod: ModuleType) -> None:
        assert mod.is_quiet(prev_rss=100_000, rss=100_400, cpu_delta_s=0.01, tick_hz=100)

    def test_rss_growth_is_not_quiet(self, mod: ModuleType) -> None:
        assert not mod.is_quiet(prev_rss=100_000, rss=101_000, cpu_delta_s=0.0, tick_hz=100)

    def test_cpu_work_is_not_quiet(self, mod: ModuleType) -> None:
        assert not mod.is_quiet(prev_rss=100_000, rss=100_000, cpu_delta_s=0.05, tick_hz=100)


def _row(wall: float, cpu: float, peak: float = 0.0, wb: float = 400.0) -> dict[str, float]:
    return {
        "wall_ms": wall,
        "server_cpu_ms": cpu,
        "server_children_cpu_ms": 0.0,
        "peak_rss_delta_kib": peak,
        "read_bytes": 0.0,
        "write_bytes": wb,
    }


def _result(**overrides: Any) -> dict[str, Any]:
    rows = {
        "read": [_row(4.0, 0.0), _row(5.0, 10.0), _row(6.0, 0.0)],
        "bash": [_row(11.0, 10.0), _row(12.0, 10.0), _row(13.0, 20.0, peak=8.0, wb=4096.0)],
    }
    result = {
        "valid": True,
        "idle": {"status": {"VmRSS": 110_000}},
        "after_warmup": {"status": {"VmRSS": 111_000}},
        "final": {"status": {"VmRSS": 111_100}},
        "per_call_rows": {"socket": rows},
    }
    result.update(overrides)
    return result


class TestBuildSummary:
    def test_summary_fields(self, mod: ModuleType) -> None:
        summary = mod.build_summary(_result(), path="socket")
        assert summary["valid"] is True
        assert summary["idle_rss_kib"] == 110_000
        assert summary["measured_rss_growth_kib"] == 100
        bash = summary["per_call"]["bash"]
        assert bash["wall_p50_ms"] == pytest.approx(12.0)
        assert bash["server_cpu_mean_ms"] == pytest.approx(40.0 / 3)
        assert bash["peak_rss_delta_kib_max"] == pytest.approx(8.0)
        assert bash["write_bytes_mean"] == pytest.approx((400 + 400 + 4096) / 3)
        assert bash["read_bytes_mean"] == 0

    def test_an_unmeasured_path_raises(self, mod: ModuleType) -> None:
        with pytest.raises(KeyError, match="relay"):
            mod.build_summary(_result(), path="relay")


def _budget(mod: ModuleType) -> Any:
    return mod.DaemonBudget(
        path="socket",
        idle_rss_kib=128_000,
        per_call_peak_rss_kib=1024,
        measured_rss_growth_kib=2048,
        per_call_read_bytes=4096,
        per_call_write_bytes=2048,
        per_call_wall_p50_ms={"read": 8.0, "bash": 18.0},
        per_call_cpu_ms={"read": 8.0, "bash": 18.0},
    )


class TestCheckBudget:
    def test_a_baseline_run_passes(self, mod: ModuleType) -> None:
        summary = mod.build_summary(_result(), path="socket")
        assert mod.check_budget(summary, _budget(mod)) == []

    def test_an_invalid_run_is_a_violation(self, mod: ModuleType) -> None:
        summary = mod.build_summary(_result(valid=False), path="socket")
        violations = mod.check_budget(summary, _budget(mod))
        assert any("invalid" in v for v in violations)

    def test_idle_memory_over_budget_is_named(self, mod: ModuleType) -> None:
        summary = mod.build_summary(_result(idle={"status": {"VmRSS": 140_000}}), path="socket")
        assert any("idle RSS" in v for v in mod.check_budget(summary, _budget(mod)))

    def test_growth_over_the_measured_calls_is_named(self, mod: ModuleType) -> None:
        summary = mod.build_summary(_result(final={"status": {"VmRSS": 120_000}}), path="socket")
        assert any("growth" in v for v in mod.check_budget(summary, _budget(mod)))

    def test_slow_latency_and_cpu_are_named_per_payload(self, mod: ModuleType) -> None:
        summary = mod.build_summary(_result(), path="socket")
        summary["per_call"]["bash"]["wall_p50_ms"] = 30.0
        summary["per_call"]["bash"]["server_cpu_mean_ms"] = 25.0
        violations = mod.check_budget(summary, _budget(mod))
        assert any(v.startswith("bash: wall p50") for v in violations)
        assert any(v.startswith("bash: server CPU") for v in violations)

    def test_per_call_memory_and_disk_are_named(self, mod: ModuleType) -> None:
        summary = mod.build_summary(_result(), path="socket")
        summary["per_call"]["read"]["peak_rss_delta_kib_max"] = 4096
        summary["per_call"]["read"]["read_bytes_mean"] = 8192
        summary["per_call"]["read"]["write_bytes_mean"] = 9000
        violations = mod.check_budget(summary, _budget(mod))
        assert any("read: peak RSS" in v for v in violations)
        assert any("read: read_bytes" in v for v in violations)
        assert any("read: write_bytes" in v for v in violations)

    def test_a_budgeted_payload_missing_from_the_run_is_named(self, mod: ModuleType) -> None:
        summary = mod.build_summary(_result(), path="socket")
        del summary["per_call"]["read"]
        assert "read: not measured" in mod.check_budget(summary, _budget(mod))


class TestLoadBudget:
    def test_the_committed_budget_loads_and_names_every_payload(self, mod: ModuleType) -> None:
        budget = mod.load_budget(BUDGET_FILE)
        assert set(budget.per_call_wall_p50_ms) == set(mod.PAYLOAD_KINDS)
        assert set(budget.per_call_cpu_ms) == set(mod.PAYLOAD_KINDS)

    def test_a_missing_key_is_refused(self, mod: ModuleType, tmp_path: Path) -> None:
        document = json.loads(BUDGET_FILE.read_text(encoding="utf-8"))
        del document["idle_rss_kib"]
        path = tmp_path / "b.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        with pytest.raises(ValueError, match="idle_rss_kib"):
            mod.load_budget(path)

    def test_a_non_positive_bound_is_refused(self, mod: ModuleType, tmp_path: Path) -> None:
        document = json.loads(BUDGET_FILE.read_text(encoding="utf-8"))
        document["per_call_cpu_ms"]["read"] = 0
        path = tmp_path / "b.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        with pytest.raises(ValueError, match="read"):
            mod.load_budget(path)

    def test_the_readme_names_the_budget_file_and_the_tool(self) -> None:
        text = README.read_text(encoding="utf-8")
        assert "daemon-budget.json" in text
        assert "scripts/perf/percall_bench.py" in text


class TestCheckCommand:
    def test_check_exits_one_on_a_violation(
        self, mod: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        result = _result(idle={"status": {"VmRSS": 10_000_000}})
        result["per_call_rows"]["socket"] = {kind: [_row(1.0, 1.0)] for kind in mod.PAYLOAD_KINDS}
        path = tmp_path / "percall.json"
        path.write_text(json.dumps(result), encoding="utf-8")
        assert mod.main(["check", str(path)]) == 1
        assert "idle RSS" in capsys.readouterr().out

    def test_check_passes_a_run_inside_the_budget(
        self, mod: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        result = _result()
        result["per_call_rows"]["socket"] = {kind: [_row(1.0, 1.0)] for kind in mod.PAYLOAD_KINDS}
        path = tmp_path / "percall.json"
        path.write_text(json.dumps(result), encoding="utf-8")
        assert mod.main(["check", str(path)]) == 0
        assert "PASS" in capsys.readouterr().out


class TestEncode:
    def test_the_envelope_is_marked_as_a_main_thread_test_probe(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        envelope = json.loads(
            mod.encode(tmp_path, tmp_path / "t.jsonl", "Read", {"file_path": "/x"}, 3)
        )
        assert envelope["synthetic_source"] == "test-probe"
        assert envelope["probe_as"] == "main"
        assert envelope["hook_event_name"] == "PreToolUse"
