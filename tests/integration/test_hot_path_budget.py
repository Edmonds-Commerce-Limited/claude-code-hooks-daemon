"""Plan 00652 Task 1.2: the hot-path budget check really measures the chain.

The standard payloads run through a controller built the way daemon start-up builds it,
over a throwaway project carrying the shipped example config, and every payload and
handler must sit inside ``CLAUDE/Performance/hot-path-budget.json``. The same check must
fail once a full config load is planted in a Bash handler's ``matches()`` (the H1
regression the plan exists to keep out).

CPU time is compared, not wall time, so other work on the host does not flake it; a
failing round is measured again, as the start-up budget does.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.handlers.pre_tool_use.scratch_unowned_entry import (
    ScratchUnownedEntryHandler,
)
from tests.load_scaling import tracing_factor

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "perf" / "hot_path_bench.py"
BUDGET_FILE = REPO_ROOT / "CLAUDE" / "Performance" / "hot-path-budget.json"
PAYLOAD_DIR = REPO_ROOT / "scripts" / "perf" / "payloads"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hot_path_bench_integration", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    return _load()


@pytest.fixture()
def project(tmp_path: Path, mod: ModuleType) -> Iterator[Path]:
    budget = mod.load_budget(BUDGET_FILE)
    root = tmp_path / "project"
    (root / ".claude").mkdir(parents=True)
    for args in (["init", "-q"], ["remote", "add", "origin", "git@github.com:test/hot-path.git"]):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    shutil.copyfile(REPO_ROOT / budget.config, root / ".claude" / "hooks-daemon.yaml")
    yield root
    mod.release_project()


def _measure(mod: ModuleType, project: Path) -> list[str]:
    budget = mod.load_budget(BUDGET_FILE)
    return mod.check_with_retry(
        project, mod.load_payloads(PAYLOAD_DIR, project), budget, factor=tracing_factor()
    )


@pytest.mark.perf_sweep
class TestHotPathBudget:
    def test_the_example_config_is_inside_the_budget(self, mod: ModuleType, project: Path) -> None:
        violations = _measure(mod, project)
        assert violations == [], "\n".join(violations)

    def test_a_planted_config_load_in_a_bash_matches_fails(
        self, mod: ModuleType, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        original = ScratchUnownedEntryHandler.matches
        config_path = project / ".claude" / "hooks-daemon.yaml"

        def planted(self: ScratchUnownedEntryHandler, hook_input: dict[str, Any]) -> bool:
            Config.load_or_default(config_path)
            return original(self, hook_input)

        monkeypatch.setattr(ScratchUnownedEntryHandler, "matches", planted)
        violations = _measure(mod, project)
        assert any("scratch-unowned-entry" in v for v in violations), violations
