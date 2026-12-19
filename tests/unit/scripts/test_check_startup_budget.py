"""Plan 00495 Task 3.1: the start-up budget check's decision logic and its wiring.

``scripts/release/check_startup_budget.py`` measures the CPU a daemon start spends
before its socket is bound and fails when the median is over the budget recorded in
``CLAUDE/Performance/startup-budget.json``. These tests pin the decision logic with
injected samples (no daemon is started) and pin that the budget, the performance
README and the release procedure agree.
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
SCRIPT = REPO_ROOT / "scripts" / "release" / "check_startup_budget.py"
BUDGET_FILE = REPO_ROOT / "CLAUDE" / "Performance" / "startup-budget.json"
README = REPO_ROOT / "CLAUDE" / "Performance" / "README.md"
RELEASING = REPO_ROOT / "CLAUDE" / "development" / "RELEASING.md"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_startup_budget", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    return _load()


def _write_budget(path: Path, **overrides: object) -> Path:
    data: dict[str, object] = {
        "cpu_seconds": 1.5,
        "samples": 3,
        "attempts": 2,
        "baseline_margin_seconds": 0.05,
        "absolute_blocking": False,
        "max_load_per_core": 0.5,
    }
    data.update(overrides)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _budget(mod: ModuleType, tmp_path: Path, **overrides: object) -> Any:
    return mod.load_budget(_write_budget(tmp_path / "b.json", **overrides))


class TestLoadBudget:
    def test_reads_every_field(self, mod: ModuleType, tmp_path: Path) -> None:
        budget = _budget(mod, tmp_path)
        assert (budget.cpu_seconds, budget.samples, budget.attempts) == (1.5, 3, 2)
        assert budget.baseline_margin_seconds == 0.05
        assert budget.absolute_blocking is False
        assert budget.max_load_per_core == 0.5

    @pytest.mark.parametrize(
        "overrides",
        [
            {"cpu_seconds": 0},
            {"cpu_seconds": -1.0},
            {"samples": 0},
            {"attempts": 0},
            {"max_load_per_core": 0},
        ],
    )
    def test_a_non_positive_value_is_refused(
        self, mod: ModuleType, tmp_path: Path, overrides: dict[str, object]
    ) -> None:
        with pytest.raises(ValueError, match="must be positive"):
            _budget(mod, tmp_path, **overrides)

    def test_a_negative_margin_is_refused(self, mod: ModuleType, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="baseline_margin_seconds"):
            _budget(mod, tmp_path, baseline_margin_seconds=-0.1)

    def test_a_non_boolean_absolute_blocking_is_refused(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        with pytest.raises(ValueError, match="absolute_blocking"):
            _budget(mod, tmp_path, absolute_blocking="no")

    @pytest.mark.parametrize(
        "field", ["samples", "baseline_margin_seconds", "absolute_blocking", "max_load_per_core"]
    )
    def test_a_missing_field_is_refused(self, mod: ModuleType, tmp_path: Path, field: str) -> None:
        path = _write_budget(tmp_path / "b.json")
        data = json.loads(path.read_text(encoding="utf-8"))
        del data[field]
        path.write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(ValueError, match=field):
            mod.load_budget(path)

    def test_a_missing_file_is_refused(self, mod: ModuleType, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            mod.load_budget(tmp_path / "absent.json")


class TestEvaluate:
    """The candidate's median against the baseline's median, plus the absolute budget."""

    def test_a_candidate_equal_to_the_baseline_passes(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        verdict = mod.evaluate([2.2, 2.2, 2.2], [2.2, 2.2, 2.2], _budget(mod, tmp_path))
        assert verdict.passed is True

    def test_a_candidate_within_the_margin_passes(self, mod: ModuleType, tmp_path: Path) -> None:
        verdict = mod.evaluate([2.0, 2.0, 2.0], [2.04, 2.04, 2.04], _budget(mod, tmp_path))
        assert verdict.passed is True

    def test_a_candidate_slower_than_the_margin_fails(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        verdict = mod.evaluate([2.0, 2.0, 2.0], [2.1, 2.1, 2.1], _budget(mod, tmp_path))
        assert verdict.passed is False
        assert verdict.baseline_median == pytest.approx(2.0)
        assert verdict.candidate_median == pytest.approx(2.1)

    def test_a_faster_candidate_passes(self, mod: ModuleType, tmp_path: Path) -> None:
        verdict = mod.evaluate([2.2, 2.2, 2.2], [1.0, 1.0, 1.0], _budget(mod, tmp_path))
        assert verdict.passed is True

    def test_one_slow_outlier_does_not_fail_the_median(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        verdict = mod.evaluate([2.0, 2.0, 2.0], [2.0, 9.0, 2.0], _budget(mod, tmp_path))
        assert verdict.passed is True

    def test_over_the_absolute_budget_does_not_fail_while_advisory(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        verdict = mod.evaluate([2.2, 2.2, 2.2], [2.2, 2.2, 2.2], _budget(mod, tmp_path))
        assert verdict.passed is True
        assert verdict.over_absolute is True

    def test_over_the_absolute_budget_fails_when_blocking(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        budget = _budget(mod, tmp_path, absolute_blocking=True)
        verdict = mod.evaluate([2.2, 2.2, 2.2], [2.2, 2.2, 2.2], budget)
        assert verdict.passed is False
        assert verdict.over_absolute is True

    def test_within_the_absolute_budget_is_not_over(self, mod: ModuleType, tmp_path: Path) -> None:
        verdict = mod.evaluate([1.0, 1.0, 1.0], [1.5, 1.5, 1.5], _budget(mod, tmp_path))
        assert verdict.over_absolute is False

    def test_no_samples_is_an_error_not_a_pass(self, mod: ModuleType, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="no samples"):
            mod.evaluate([], [1.0], _budget(mod, tmp_path))
        with pytest.raises(ValueError, match="no samples"):
            mod.evaluate([1.0], [], _budget(mod, tmp_path))


class TestCheck:
    """``check`` interleaves the two sides and retries a failing round."""

    def test_the_sides_are_measured_interleaved(self, mod: ModuleType, tmp_path: Path) -> None:
        order: list[str] = []

        def baseline() -> float:
            order.append("B")
            return 1.0

        def candidate() -> float:
            order.append("C")
            return 1.0

        verdict = mod.check(_budget(mod, tmp_path), baseline, candidate)
        assert verdict.passed is True
        assert order == ["B", "C", "B", "C", "B", "C"]

    def test_a_noisy_first_round_passes_on_the_retry(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        candidate_readings = iter([3.0, 3.0, 3.0, 1.0, 1.0, 1.0])
        verdict = mod.check(
            _budget(mod, tmp_path), lambda: 1.0, lambda: next(candidate_readings)
        )
        assert verdict.passed is True

    def test_a_planted_slowdown_fails_every_round(self, mod: ModuleType, tmp_path: Path) -> None:
        calls: list[int] = []

        def candidate() -> float:
            calls.append(1)
            return 3.0

        verdict = mod.check(_budget(mod, tmp_path), lambda: 1.0, candidate)
        assert verdict.passed is False
        assert len(calls) == 6  # `attempts` rounds of `samples`

    def test_a_measurement_failure_propagates(self, mod: ModuleType, tmp_path: Path) -> None:
        def baseline() -> float:
            raise mod.MeasurementError("probe exited 1")

        with pytest.raises(mod.MeasurementError, match="probe exited 1"):
            mod.check(_budget(mod, tmp_path), baseline, lambda: 1.0)


class TestLoadPerCore:
    def test_is_the_one_minute_load_over_the_cores(self, mod: ModuleType) -> None:
        assert mod.load_per_core(lambda: (4.0, 9.0, 9.0), lambda: 8) == pytest.approx(0.5)

    def test_an_unknown_core_count_is_an_error(self, mod: ModuleType) -> None:
        with pytest.raises(mod.MeasurementError, match="CPU count"):
            mod.load_per_core(lambda: (1.0, 1.0, 1.0), lambda: None)


class TestGate:
    """``gate`` is the whole decision with the measuring and the load reading injected."""

    def _run(
        self, mod: ModuleType, tmp_path: Path, *, load: float, candidate: float, **overrides: object
    ) -> tuple[int, str]:
        return mod.gate(
            _budget(mod, tmp_path, **overrides),
            measure_baseline=lambda: 2.2,
            measure_candidate=lambda: candidate,
            baseline_label="v3.80.5",
            load_per_core=load,
            max_load_per_core=_budget(mod, tmp_path, **overrides).max_load_per_core,
        )

    def test_a_loaded_host_is_refused_with_its_own_exit_code(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        code, text = self._run(mod, tmp_path, load=0.9, candidate=2.2)
        assert code == mod.EXIT_TOO_LOADED
        assert code not in (mod.EXIT_PASS, mod.EXIT_FAIL, mod.EXIT_MEASUREMENT_FAILED)
        assert "too loaded" in text
        assert "0.90" in text
        assert "PASS" not in text and "FAIL" not in text

    def test_a_loaded_host_is_never_measured(self, mod: ModuleType, tmp_path: Path) -> None:
        def explode() -> float:
            raise AssertionError("measured on a loaded host")

        code, _ = mod.gate(
            _budget(mod, tmp_path),
            measure_baseline=explode,
            measure_candidate=explode,
            baseline_label="v3.80.5",
            load_per_core=2.0,
            max_load_per_core=0.5,
        )
        assert code == mod.EXIT_TOO_LOADED

    def test_a_load_exactly_at_the_limit_is_measured(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        code, _ = self._run(mod, tmp_path, load=0.5, candidate=2.2)
        assert code == mod.EXIT_PASS

    def test_a_candidate_as_slow_as_the_baseline_passes_and_warns_about_867(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        code, text = self._run(mod, tmp_path, load=0.1, candidate=2.2)
        assert code == mod.EXIT_PASS
        assert "PASS" in text
        assert "v3.80.5" in text
        assert "WARNING" in text and "#867" in text
        assert "becomes blocking again when #867 lands (v3.80.7)" in text

    def test_a_slower_candidate_fails_naming_both_medians(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        code, text = self._run(mod, tmp_path, load=0.1, candidate=2.6)
        assert code == mod.EXIT_FAIL
        assert "FAIL" in text
        assert "2.60" in text and "2.20" in text

    def test_an_absolute_over_budget_fails_when_blocking(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        code, text = self._run(mod, tmp_path, load=0.1, candidate=2.2, absolute_blocking=True)
        assert code == mod.EXIT_FAIL
        assert "absolute" in text

    def test_a_candidate_within_the_absolute_budget_has_no_warning(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        code, text = self._run(mod, tmp_path, load=0.1, candidate=1.0)
        assert code == mod.EXIT_PASS
        assert "WARNING" not in text

    def test_a_measurement_failure_has_its_own_exit_code(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        def broken() -> float:
            raise mod.MeasurementError("probe exited 1")

        code, text = mod.gate(
            _budget(mod, tmp_path),
            measure_baseline=broken,
            measure_candidate=lambda: 1.0,
            baseline_label="v3.80.5",
            load_per_core=0.1,
            max_load_per_core=0.5,
        )
        assert code == mod.EXIT_MEASUREMENT_FAILED
        assert "MEASUREMENT FAILED" in text


class TestLatestReleaseTag:
    def test_picks_the_highest_version_not_the_newest_string(self, mod: ModuleType) -> None:
        tags = ["v3.80.5", "v3.9.0", "v3.80.10", "not-a-release", "v3.80.4"]
        assert mod.latest_release_tag(tags) == "v3.80.10"

    def test_no_release_tag_is_an_error(self, mod: ModuleType) -> None:
        with pytest.raises(mod.MeasurementError, match="no release tag"):
            mod.latest_release_tag(["nightly"])


class TestTheShippedBudget:
    def test_the_budget_file_loads(self, mod: ModuleType) -> None:
        budget = mod.load_budget(BUDGET_FILE)
        assert budget.cpu_seconds > 0

    def test_the_absolute_budget_is_advisory_until_867_lands(self, mod: ModuleType) -> None:
        budget = mod.load_budget(BUDGET_FILE)
        assert budget.absolute_blocking is False
        assert budget.baseline_margin_seconds == 0.05

    def test_the_readme_records_the_budget_value(self, mod: ModuleType) -> None:
        budget = mod.load_budget(BUDGET_FILE)
        assert f"{budget.cpu_seconds:g} s CPU" in README.read_text(encoding="utf-8")


class TestTheReleaseProcedureRunsIt:
    def test_the_check_runs_before_the_tag_is_created(self) -> None:
        text = RELEASING.read_text(encoding="utf-8")
        check = text.find("scripts/release/check_startup_budget.py")
        tag = text.find("git tag -a vX.Y.Z -m")
        assert check != -1, "RELEASING.md must run check_startup_budget.py"
        assert tag != -1
        assert check < tag, "the start-up budget check must run BEFORE the tag is created"

    def test_step_8b_says_the_absolute_is_advisory_until_867(self) -> None:
        text = RELEASING.read_text(encoding="utf-8")
        assert "the 2 s absolute becomes blocking again when #867 lands (v3.80.7)" in text

    def test_it_is_a_blocking_gate_in_the_pipeline_overview(self) -> None:
        text = RELEASING.read_text(encoding="utf-8")
        assert "Start-up Budget Gate" in text
