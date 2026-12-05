"""Tests for the pure parsers in ``scripts/measure_daemon_memory.py`` (Plan 00648 Task 1.1)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "measure_daemon_memory.py"

_STATUS = """Name:\tpython
VmPeak:\t  400000 kB
VmHWM:\t  349960 kB
VmRSS:\t  211724 kB
RssAnon:\t  199816 kB
RssFile:\t   11908 kB
Threads:\t3
"""

_ROLLUP = """00400000-ffffffff ---p 00000000 00:00 0   [rollup]
Rss:                 211724 kB
Pss:                 205000 kB
Shared_Clean:          9000 kB
Shared_Dirty:             0 kB
Private_Clean:         3000 kB
Private_Dirty:       199000 kB
"""

_IMPORTTIME = """import time: self [us] | cumulative | imported package
import time:       100 |        100 |   _io
import time:       200 |       5200 | json
import time:      3000 |       5000 |   json.decoder
"""


@pytest.fixture(scope="module")
def measure() -> ModuleType:
    """The script, imported from its path."""
    spec = importlib.util.spec_from_file_location("measure_daemon_memory", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class TestParseStatus:
    """``/proc/<pid>/status`` fields."""

    def test_reads_the_named_fields(self, measure: ModuleType) -> None:
        parsed = measure.parse_status(_STATUS)

        assert parsed == {
            "VmRSS": 211724,
            "VmHWM": 349960,
            "RssAnon": 199816,
            "Threads": 3,
        }

    def test_a_missing_field_is_absent_not_zero(self, measure: ModuleType) -> None:
        assert "VmHWM" not in measure.parse_status("VmRSS:\t 5 kB\n")


class TestParseSmapsRollup:
    """``/proc/<pid>/smaps_rollup`` Pss and Private (USS)."""

    def test_uss_is_private_clean_plus_private_dirty(self, measure: ModuleType) -> None:
        parsed = measure.parse_smaps_rollup(_ROLLUP)

        assert parsed == {"Pss": 205000, "Uss": 202000}

    def test_unreadable_rollup_gives_an_empty_mapping(self, measure: ModuleType) -> None:
        assert measure.parse_smaps_rollup("") == {}


class TestParseImporttime:
    """``python -X importtime`` stderr."""

    def test_rows_sorted_by_cumulative_descending(self, measure: ModuleType) -> None:
        rows = measure.parse_importtime(_IMPORTTIME)

        assert [row.name for row in rows] == ["json", "json.decoder", "_io"]
        assert rows[0].cumulative_us == 5200
        assert rows[0].self_us == 200

    def test_header_and_noise_lines_are_skipped(self, measure: ModuleType) -> None:
        assert measure.parse_importtime("hello\nimport time: self [us] | cumulative | x\n") == []


class TestRefuseExistingRoot:
    """The daemon mode starts and stops a daemon for --root, so it must be new."""

    def test_a_populated_directory_is_refused(self, measure: ModuleType, tmp_path: Path) -> None:
        (tmp_path / ".git").mkdir()
        with pytest.raises(ValueError, match="new, empty directory"):
            measure.refuse_existing_root(tmp_path)

    def test_a_file_is_refused(self, measure: ModuleType, tmp_path: Path) -> None:
        target = tmp_path / "f"
        target.write_text("x")
        with pytest.raises(ValueError, match="new, empty directory"):
            measure.refuse_existing_root(target)

    def test_an_absent_or_empty_root_is_accepted(self, measure: ModuleType, tmp_path: Path) -> None:
        measure.refuse_existing_root(tmp_path / "new")
        measure.refuse_existing_root(tmp_path)


class TestPercentile:
    """The sample-time table's formatting helper."""

    def test_kib_to_mib_one_decimal(self, measure: ModuleType) -> None:
        assert measure.kib_to_mib(211724) == pytest.approx(206.8, abs=0.05)
