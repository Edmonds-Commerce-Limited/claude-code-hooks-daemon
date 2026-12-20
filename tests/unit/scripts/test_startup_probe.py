"""Plan 00658 Task 1.7: the start-up probe (``scripts/perf/startup_probe.py``).

The probe runs fresh processes that build the controller the way ``cmd_start`` does before
it binds, and one ``-X importtime`` run per config. These tests pin the parsing of the probe's
output and of importtime's table, and the per-config summary, with fixture text only.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "perf" / "startup_probe.py"

IMPORTTIME = """import time: self [us] | cumulative | imported package
import time:       100 |        100 |   _io
import time:      2000 |       5000 | claude_code_hooks_daemon
import time:      3000 |       3000 |   claude_code_hooks_daemon.config.models
import time:       500 |        700 | pydantic
import time:       200 |        200 |   pydantic.fields
some unrelated stderr line
"""


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("startup_probe", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    return _load()


class TestParseProbeOutput:
    def test_last_line_holds_the_five_numbers(self, mod: ModuleType) -> None:
        got = mod.parse_probe_output("a log line\n0.6 1.4 1.7 1.8 1092\n")
        assert got.import_cpu_s == pytest.approx(0.6)
        assert got.config_cpu_s == pytest.approx(0.8)
        assert got.build_cpu_s == pytest.approx(0.3)
        assert got.cpu_s == pytest.approx(1.7)
        assert got.wall_s == pytest.approx(1.8)
        assert got.modules == 1092

    def test_a_short_line_fails_loudly(self, mod: ModuleType) -> None:
        with pytest.raises(ValueError, match="probe"):
            mod.parse_probe_output("0.6 1.4\n")

    def test_empty_output_fails_loudly(self, mod: ModuleType) -> None:
        with pytest.raises(ValueError, match="probe"):
            mod.parse_probe_output("")


class TestParseImporttime:
    def test_counts_and_totals(self, mod: ModuleType) -> None:
        got = mod.parse_importtime(IMPORTTIME)
        assert got["modules_imported"] == 5
        assert got["daemon_modules"] == 2
        assert got["total_self_ms"] == pytest.approx(5.8)
        assert got["daemon_package_self_ms"] == pytest.approx(5.0)

    def test_packages_and_modules_are_ranked_by_self_time(self, mod: ModuleType) -> None:
        got = mod.parse_importtime(IMPORTTIME)
        assert got["top_packages_self_ms"][0] == {"package": "claude_code_hooks_daemon", "ms": 5.0}
        assert got["top_packages_self_ms"][1] == {"package": "pydantic", "ms": 0.7}
        top = got["top_modules_self_ms"][0]
        assert top == {
            "module": "claude_code_hooks_daemon.config.models",
            "self_ms": 3.0,
            "cum_ms": 3.0,
        }

    def test_no_table_gives_zero_modules(self, mod: ModuleType) -> None:
        assert mod.parse_importtime("nothing here\n")["modules_imported"] == 0


class TestSummariseSamples:
    def test_medians_and_cpu_range(self, mod: ModuleType) -> None:
        samples = [
            mod.ProbeSample(0.6, 0.8, 0.2, 1.6, 1.7, 1000),
            mod.ProbeSample(0.7, 0.9, 0.2, 1.8, 1.9, 1000),
            mod.ProbeSample(0.7, 0.8, 0.3, 2.4, 2.5, 1000),
        ]
        got = mod.summarise_samples(samples)
        assert got["median"]["cpu_s"] == pytest.approx(1.8)
        assert got["median"]["import_cpu_s"] == pytest.approx(0.7)
        assert got["min_cpu_s"] == pytest.approx(1.6)
        assert got["max_cpu_s"] == pytest.approx(2.4)

    def test_no_samples_raises(self, mod: ModuleType) -> None:
        with pytest.raises(ValueError, match="no samples"):
            mod.summarise_samples([])
