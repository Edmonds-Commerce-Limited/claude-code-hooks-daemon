"""``scripts/release/backfill_config_surfaces.py`` (Plan 00645 Task 1.3).

Each released tag's surface is built from THAT tag's own models and handler
registry, extracted to a throwaway directory, with this tree's surface walker
copied beside them. N798 is the reason: ``branches.home`` arrived in v3.74.0,
so the v3.73.1 surface must not know it.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from claude_code_hooks_daemon.config.surface import CURRENT_SURFACE_NAME, SURFACES_DIR

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "release" / "backfill_config_surfaces.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("backfill_config_surfaces", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    return _load()


def _has_tag(tag: str) -> bool:
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}"],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
    )
    return result.returncode == 0


class TestReleaseTags:
    def test_keeps_release_tags_from_the_floor_in_version_order(self, mod: ModuleType) -> None:
        tags = ["v3.7.0", "v3.70.0", "v3.68.0", "v3.69.0", "v3.70.0-rc1", "latest", "v3.67.0"]
        assert mod.release_tags(tags, floor="v3.68.0") == ["v3.68.0", "v3.69.0", "v3.70.0"]

    def test_the_default_floor_is_the_first_release_with_a_pin(self, mod: ModuleType) -> None:
        assert mod.DEFAULT_FLOOR == "v3.68.0"


class TestEmit:
    def test_emit_on_this_tree_prints_the_current_surface(self) -> None:
        env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")}
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--emit"],
            capture_output=True,
            check=True,
            env=env,
            cwd=REPO_ROOT,
            text=True,
        )
        assert result.stdout == (SURFACES_DIR / CURRENT_SURFACE_NAME).read_text(encoding="utf-8")


@pytest.mark.skipif(not _has_tag("v3.73.1"), reason="release tags not fetched")
class TestBackfillOneTag:
    def test_the_n798_release_does_not_know_branches_home(
        self, mod: ModuleType, tmp_path: Path
    ) -> None:
        assert mod.main(["--dir", str(tmp_path), "--tags", "v3.73.1"]) == 0
        surface = json.loads((tmp_path / "v3.73.1.json").read_text(encoding="utf-8"))
        branches = surface["root"]["fields"]["branches"]
        assert branches["open"] is False
        assert "home" not in branches["fields"]
        handlers = surface["root"]["fields"]["handlers"]
        assert "destructive_git" in handlers["fields"]["pre_tool_use"]["handler_names"]

    def test_a_tag_that_does_not_exist_gets_no_file(self, mod: ModuleType, tmp_path: Path) -> None:
        assert mod.main(["--dir", str(tmp_path), "--tags", "v0.0.0"]) == 1
        assert not any(tmp_path.iterdir())
