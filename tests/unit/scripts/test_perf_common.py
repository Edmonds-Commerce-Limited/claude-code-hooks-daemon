"""Plan 00658 Task 1.7: the shared /proc readers and statistics of ``scripts/perf/``.

``scripts/perf/perf_common.py`` is what the daemon benches (start-up probe, per-call bench,
relay RSS, RSS sampler) read ``/proc`` and summarise numbers through. These tests feed it
fixture ``/proc`` text and a fake ``/proc`` tree, so none needs a daemon or a quiet host.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "perf" / "perf_common.py"

STATUS_TEXT = """Name:\tpython
Umask:\t0022
State:\tS (sleeping)
VmPeak:\t  300000 kB
VmHWM:\t  120000 kB
VmRSS:\t  110792 kB
RssAnon:\t   99448 kB
RssFile:\t   11344 kB
VmSwap:\t       0 kB
Threads:\t5
"""

SMAPS_TEXT = """55d0c0000000-7ffd00000000 ---p 00000000 00:00 0                          [rollup]
Rss:              110792 kB
Pss:              101078 kB
Pss_Anon:          99000 kB
Private_Dirty:     99500 kB
Anonymous:         99448 kB
Swap:                  0 kB
"""

IO_TEXT = """rchar: 2442
wchar: 489
syscr: 12
syscw: 3
read_bytes: 0
write_bytes: 4096
cancelled_write_bytes: 0
"""

# Field 2 (comm) holds a space and a ")" to prove the parser splits on the LAST ")".
# After it: state(3) ... utime(14)=250 stime(15)=50 cutime(16)=30 cstime(17)=20.
STAT_TEXT = "4242 (py thon) x) S 1 4242 4242 0 -1 4194560 100 0 0 0 250 50 30 20 20 0 5 0 1 2 3\n"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("perf_common", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    return _load()


@pytest.fixture
def fake_proc(tmp_path: Path) -> Path:
    pid_dir = tmp_path / "4242"
    (pid_dir / "fd").mkdir(parents=True)
    for fd in ("0", "1", "2"):
        (pid_dir / "fd" / fd).write_text("", encoding="ascii")
    (pid_dir / "status").write_text(STATUS_TEXT, encoding="ascii")
    (pid_dir / "smaps_rollup").write_text(SMAPS_TEXT, encoding="ascii")
    (pid_dir / "io").write_text(IO_TEXT, encoding="ascii")
    (pid_dir / "stat").write_text(STAT_TEXT, encoding="ascii")
    return tmp_path


class TestParseKeyed:
    def test_status_keys_are_read_in_kib(self, mod: ModuleType) -> None:
        got = mod.parse_keyed(STATUS_TEXT, mod.STATUS_KEYS)
        assert got == {
            "VmRSS": 110792,
            "VmHWM": 120000,
            "RssAnon": 99448,
            "RssFile": 11344,
            "VmSwap": 0,
            "Threads": 5,
        }

    def test_unlisted_keys_are_ignored(self, mod: ModuleType) -> None:
        assert "VmPeak" not in mod.parse_keyed(STATUS_TEXT, mod.STATUS_KEYS)

    def test_smaps_header_line_is_skipped(self, mod: ModuleType) -> None:
        got = mod.parse_keyed(SMAPS_TEXT, mod.SMAPS_KEYS, skip_lines=1)
        assert got["Pss"] == 101078
        assert got["Anonymous"] == 99448

    def test_io_counters_are_bytes(self, mod: ModuleType) -> None:
        got = mod.parse_keyed(IO_TEXT, mod.IO_KEYS)
        assert got["write_bytes"] == 4096
        assert got["rchar"] == 2442

    def test_a_non_numeric_value_fails_loudly(self, mod: ModuleType) -> None:
        with pytest.raises(ValueError, match="VmRSS"):
            mod.parse_keyed("VmRSS:\tlots kB\n", ("VmRSS",))


class TestParseStatCpu:
    def test_self_and_children_seconds(self, mod: ModuleType) -> None:
        cpu = mod.parse_stat_cpu(STAT_TEXT, tick_hz=100)
        assert cpu.self_s == pytest.approx(3.0)
        assert cpu.children_s == pytest.approx(0.5)

    def test_a_truncated_line_fails_loudly(self, mod: ModuleType) -> None:
        with pytest.raises(ValueError, match="stat"):
            mod.parse_stat_cpu("4242 (python) S 1 2 3\n", tick_hz=100)


class TestProcReaders:
    def test_readers_use_the_given_proc_root(self, mod: ModuleType, fake_proc: Path) -> None:
        assert mod.read_status(4242, proc_root=fake_proc)["VmRSS"] == 110792
        assert mod.read_smaps_rollup(4242, proc_root=fake_proc)["Pss"] == 101078
        assert mod.read_io(4242, proc_root=fake_proc)["write_bytes"] == 4096
        assert mod.read_cpu(4242, proc_root=fake_proc, tick_hz=100).children_s == pytest.approx(0.5)
        assert mod.fd_count(4242, proc_root=fake_proc) == 3

    def test_a_missing_process_raises_file_not_found(
        self, mod: ModuleType, fake_proc: Path
    ) -> None:
        with pytest.raises(FileNotFoundError):
            mod.read_status(999999, proc_root=fake_proc)


class TestPercentile:
    def test_nearest_rank(self, mod: ModuleType) -> None:
        values = [float(v) for v in range(1, 11)]
        assert mod.percentile(values, 50) == 5.0
        assert mod.percentile(values, 90) == 9.0
        assert mod.percentile(values, 100) == 10.0

    def test_order_does_not_matter(self, mod: ModuleType) -> None:
        assert mod.percentile([3.0, 1.0, 2.0], 50) == 2.0

    def test_single_value(self, mod: ModuleType) -> None:
        assert mod.percentile([7.0], 90) == 7.0

    def test_empty_raises(self, mod: ModuleType) -> None:
        with pytest.raises(ValueError, match="no values"):
            mod.percentile([], 50)

    @pytest.mark.parametrize("p", [0, -1, 101])
    def test_out_of_range_raises(self, mod: ModuleType, p: float) -> None:
        with pytest.raises(ValueError, match="percentile"):
            mod.percentile([1.0], p)


class TestSummarise:
    def test_fields(self, mod: ModuleType) -> None:
        got = mod.summarise([1.0, 2.0, 3.0, 4.0])
        assert got == {"p50": 2.5, "p90": 4.0, "max": 4.0, "mean": 2.5}

    def test_empty_raises(self, mod: ModuleType) -> None:
        with pytest.raises(ValueError, match="no values"):
            mod.summarise([])


class TestHostSuffix:
    def test_lowercased_and_spaces_dashed(self, mod: ModuleType) -> None:
        assert mod.host_suffix("My Host") == "-my-host"

    def test_plain(self, mod: ModuleType) -> None:
        assert mod.host_suffix("4e9e66e95d5d") == "-4e9e66e95d5d"


class TestClassifyResponse:
    def test_empty_object_is_allow_empty(self, mod: ModuleType) -> None:
        assert mod.classify_response(b"{}") == "allow-empty"
        assert mod.classify_response(b"") == "allow-empty"

    def test_context_without_decision_is_allow_context(self, mod: ModuleType) -> None:
        raw = b'{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "x"}}'
        assert mod.classify_response(raw) == "allow-context"

    def test_permission_decision_wins(self, mod: ModuleType) -> None:
        raw = b'{"hookSpecificOutput": {"permissionDecision": "deny"}}'
        assert mod.classify_response(raw) == "deny"

    def test_top_level_decision(self, mod: ModuleType) -> None:
        assert mod.classify_response(b'{"decision": "block"}') == "block"

    def test_garbage_is_unparseable(self, mod: ModuleType) -> None:
        assert mod.classify_response(b"not json") == "unparseable"

    def test_a_non_object_is_unparseable(self, mod: ModuleType) -> None:
        assert mod.classify_response(b"[1, 2]") == "unparseable"


class TestCheckoutFromCommonDir:
    def test_a_worktree_resolves_to_the_main_checkout(self, mod: ModuleType) -> None:
        assert mod.checkout_from_common_dir(Path("/workspace/.git")) == Path("/workspace")

    def test_a_common_dir_not_named_git_is_refused(self, mod: ModuleType) -> None:
        with pytest.raises(ValueError, match="bare"):
            mod.checkout_from_common_dir(Path("/srv/repo.git"))
