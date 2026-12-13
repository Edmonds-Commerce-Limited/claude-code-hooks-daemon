"""Plan 00658 Task 1.7: the checked per-call bench (``scripts/perf/percall_bench.py``).

The bench starts its own daemon, sends the standard payloads and reads the daemon's ``/proc``
around each call. These tests pin what decides a result without any daemon: the response
checks, the start-output parsing, the settle rule, the summary a run is reduced to, and the
comparison with ``CLAUDE/Performance/daemon-budget.json``.
"""

from __future__ import annotations

import importlib.util
import json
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
