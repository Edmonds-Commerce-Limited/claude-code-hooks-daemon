"""``scripts/release/write_config_surface.py`` (Plan 00645 Task 1.2).

It writes this source tree's config surface to ``config_surfaces/current.json``
and, at release time, the same text to ``v<version>.json``.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from claude_code_hooks_daemon.config.surface import release_surface, render_surface

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "release" / "write_config_surface.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("write_config_surface", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod() -> ModuleType:
    return _load()


def test_writes_the_current_surface(mod: ModuleType, tmp_path: Path) -> None:
    assert mod.main(["--dir", str(tmp_path)]) == 0
    assert (tmp_path / "current.json").read_text(encoding="utf-8") == render_surface(
        release_surface()
    )
    assert sorted(p.name for p in tmp_path.iterdir()) == ["current.json"]


def test_release_also_writes_the_versioned_copy(mod: ModuleType, tmp_path: Path) -> None:
    assert mod.main(["--dir", str(tmp_path), "--release", "9.9.9"]) == 0
    current = (tmp_path / "current.json").read_text(encoding="utf-8")
    assert (tmp_path / "v9.9.9.json").read_text(encoding="utf-8") == current


def test_a_malformed_release_version_is_refused(mod: ModuleType, tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        mod.main(["--dir", str(tmp_path), "--release", "next"])
    assert not any(tmp_path.iterdir())
