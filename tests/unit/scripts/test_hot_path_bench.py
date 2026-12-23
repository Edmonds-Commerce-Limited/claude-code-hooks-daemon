"""Plan 00652 Task 1.2: the hot-path benchmark's budget logic and its wiring.

``scripts/perf/hot_path_bench.py`` runs the standard payloads through an in-process
controller and compares CPU time with ``CLAUDE/Performance/hot-path-budget.json``.
These tests pin the decision logic with injected results (no controller is built) and
pin that the budget names every standard payload.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "perf" / "hot_path_bench.py"
BUDGET_FILE = REPO_ROOT / "CLAUDE" / "Performance" / "hot-path-budget.json"
PAYLOAD_DIR = REPO_ROOT / "scripts" / "perf" / "payloads"
README = REPO_ROOT / "CLAUDE" / "Performance" / "README.md"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hot_path_bench", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    return _load()


def _stats(mod: ModuleType, request: float, handlers: dict[str, float]) -> object:
    return mod.PayloadStats(
        request_cpu_ms=request, request_wall_ms=request, handler_cpu_ms=handlers
    )


def _budget(mod: ModuleType) -> object:
    return mod.Budget(
        config=".claude/hooks-daemon.yaml.example",
        rounds=5,
        warmup=1,
        attempts=2,
        request_cpu_ms={"bash": 20.0},
        handler_cpu_ms=5.0,
        handler_overrides={"bash": {"slow-handler": 12.0}},
    )


class TestCheckBudget:
    def test_within_budget_has_no_violations(self, mod: ModuleType) -> None:
        results = {"bash": _stats(mod, 10.0, {"a": 1.0, "slow-handler": 11.0})}
        assert mod.check_budget(results, _budget(mod)) == []

    def test_a_slow_request_is_named(self, mod: ModuleType) -> None:
        results = {"bash": _stats(mod, 25.0, {"a": 1.0})}
        violations = mod.check_budget(results, _budget(mod))
        assert len(violations) == 1
        assert "bash" in violations[0] and "request" in violations[0]

    def test_a_slow_handler_is_named(self, mod: ModuleType) -> None:
        results = {"bash": _stats(mod, 10.0, {"scratch-unowned-entry": 6.0})}
        violations = mod.check_budget(results, _budget(mod))
        assert len(violations) == 1
        assert "scratch-unowned-entry" in violations[0]

    def test_an_override_raises_only_its_own_handler(self, mod: ModuleType) -> None:
        results = {"bash": _stats(mod, 10.0, {"slow-handler": 13.0})}
        assert len(mod.check_budget(results, _budget(mod))) == 1

    def test_the_factor_scales_every_bound(self, mod: ModuleType) -> None:
        results = {"bash": _stats(mod, 30.0, {"a": 7.0})}
        assert mod.check_budget(results, _budget(mod), factor=2.0) == []

    def test_a_payload_missing_from_the_results_is_a_violation(self, mod: ModuleType) -> None:
        violations = mod.check_budget({}, _budget(mod))
        assert violations and "bash" in violations[0]

    def test_a_non_positive_factor_is_rejected(self, mod: ModuleType) -> None:
        with pytest.raises(ValueError):
            mod.check_budget({}, _budget(mod), factor=0.0)


class TestMedian:
    def test_odd_and_even(self, mod: ModuleType) -> None:
        assert mod.median([3.0, 1.0, 2.0]) == 2.0
        assert mod.median([4.0, 1.0, 2.0, 3.0]) == 2.5

    def test_empty_is_rejected(self, mod: ModuleType) -> None:
        with pytest.raises(ValueError):
            mod.median([])


class TestPayloads:
    def test_project_placeholder_is_substituted(self, mod: ModuleType, tmp_path: Path) -> None:
        payloads = mod.load_payloads(PAYLOAD_DIR, tmp_path)
        text = json.dumps(payloads)
        assert mod.PROJECT_PLACEHOLDER not in text
        assert str(tmp_path) in text

    def test_the_standard_set_is_the_seven_measured_payloads(self, mod: ModuleType) -> None:
        names = set(mod.load_payloads(PAYLOAD_DIR, REPO_ROOT))
        assert names == {"bash", "edit", "write1k", "write4k", "write16k", "read", "post_bash"}

    def test_every_payload_is_a_request_envelope(self, mod: ModuleType) -> None:
        for name, payload in mod.load_payloads(PAYLOAD_DIR, REPO_ROOT).items():
            assert payload["event"] in {"PreToolUse", "PostToolUse"}, name
            assert payload["hook_input"]["synthetic_source"] == "manual-probe", name

    def test_an_empty_directory_is_rejected(self, mod: ModuleType, tmp_path: Path) -> None:
        with pytest.raises(ValueError):
            mod.load_payloads(tmp_path, tmp_path)


class TestTheShippedBudget:
    def test_it_loads_and_names_every_standard_payload(self, mod: ModuleType) -> None:
        budget = mod.load_budget(BUDGET_FILE)
        assert set(budget.request_cpu_ms) == set(mod.load_payloads(PAYLOAD_DIR, REPO_ROOT))
        assert (REPO_ROOT / budget.config).is_file()
        assert budget.attempts >= 2

    def test_the_readme_documents_the_check(self) -> None:
        text = README.read_text(encoding="utf-8")
        assert "hot-path-budget.json" in text
        assert "scripts/perf/hot_path_bench.py" in text

    def test_a_malformed_budget_is_rejected(self, mod: ModuleType, tmp_path: Path) -> None:
        path = tmp_path / "budget.json"
        path.write_text(json.dumps({"rounds": 3}), encoding="utf-8")
        with pytest.raises(ValueError):
            mod.load_budget(path)
