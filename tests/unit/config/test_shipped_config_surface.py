"""The config surface shipped in the package (Plan 00645 Task 1.2).

A config is judged against the release its ``daemon.expected_version`` pins,
so each release ships its own surface under ``config_surfaces/``. This source
tree's surface is ``current.json``; ``/release`` copies it to ``v<version>.json``
(``scripts/release/write_config_surface.py --release <version>``). These tests
fail when a model or a handler changes without the shipped file following it.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from claude_code_hooks_daemon.config.surface import (
    CURRENT_SURFACE_NAME,
    SURFACE_FORMAT_VERSION,
    SURFACES_DIR,
    release_surface,
    render_surface,
    surface_file_name,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
REGENERATE = "scripts/release/write_config_surface.py"


def test_the_current_surface_matches_this_source_tree() -> None:
    shipped = (SURFACES_DIR / CURRENT_SURFACE_NAME).read_text(encoding="utf-8")
    assert shipped == render_surface(
        release_surface()
    ), f"config_surfaces/{CURRENT_SURFACE_NAME} is stale; regenerate it with {REGENERATE}"


def test_the_shipped_surface_is_compact() -> None:
    # The handler block is recorded once (Task 1.2); repeated per event the
    # file was about 98 KB.
    assert (SURFACES_DIR / CURRENT_SURFACE_NAME).stat().st_size < 70_000


def test_every_versioned_surface_is_a_surface() -> None:
    for path in SURFACES_DIR.glob("v*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data["surface_format"], int), path.name
        assert data["root"]["model"] == "Config", path.name


def test_surface_file_names_carry_the_version() -> None:
    assert surface_file_name("3.78.0") == "v3.78.0.json"
    assert surface_file_name("v3.78.0") == "v3.78.0.json"


def test_the_current_surface_carries_the_current_format() -> None:
    data = json.loads((SURFACES_DIR / CURRENT_SURFACE_NAME).read_text(encoding="utf-8"))
    assert data["surface_format"] == SURFACE_FORMAT_VERSION


def test_the_surfaces_are_package_data() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    package_data = pyproject["tool"]["setuptools"]["package-data"]["claude_code_hooks_daemon"]
    assert "config_surfaces/*.json" in package_data


def test_the_release_procedure_writes_the_versioned_surface() -> None:
    releasing = (REPO_ROOT / "CLAUDE" / "development" / "RELEASING.md").read_text(encoding="utf-8")
    assert f"{REGENERATE} --release" in releasing


def _branches_fields(version: str) -> set[str]:
    data = json.loads((SURFACES_DIR / f"v{version}.json").read_text(encoding="utf-8"))
    return set(data["root"]["fields"]["branches"]["fields"])


def test_the_backfill_pins_n798_branches_home_to_v3_74_0() -> None:
    # Built from each tag's own models (Task 1.3).
    assert "home" not in _branches_fields("3.73.2")
    assert "home" in _branches_fields("3.74.0")


def test_every_release_from_the_floor_ships_a_surface() -> None:
    names = {path.name for path in SURFACES_DIR.glob("v*.json")}
    assert {"v3.68.0.json", "v3.73.1.json", "v3.78.0.json"} <= names
