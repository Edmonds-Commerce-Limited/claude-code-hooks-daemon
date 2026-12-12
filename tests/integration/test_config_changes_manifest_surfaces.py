"""Each manifest ``added`` key is absent at V-1 and present at V (Plan 00645 Task 1.4).

The config-changes manifests tell a client which keys a release introduced;
the shipped surfaces (``config_surfaces/``) say which keys each release's
models accept. The two are written by different hands, and a manifest that
names the wrong release sends a client's config ahead of its pin (N798).

Enforced from this release on: every staged (UNRELEASED) manifest against
this tree's ``current.json`` and the newest released surface, and every
released manifest newer than ``_ENFORCED_AFTER`` against its own surface and
the one before it. Released manifests up to it are reported: their surfaces
and manifests are history and do not change, so their disagreements are
recorded in ``_REPORTED_OLDER``, which the test keeps exact.

A key the surface cannot judge (a handler's ``options``, recorded as an open
map) is skipped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.surface import (
    CURRENT_SURFACE_NAME,
    SURFACES_DIR,
    surface_file_name,
)
from claude_code_hooks_daemon.config.surface_keys import KeyStatus, key_status
from claude_code_hooks_daemon.install.config_migrations import (
    load_manifest,
    unreleased_manifests_dir,
)
from claude_code_hooks_daemon.install.version_parse import parse_version_tuple

_MANIFEST_DIR = Path(__file__).resolve().parents[2] / "CLAUDE" / "UPGRADES" / "config-changes"

#: The newest release with a shipped surface when the check was introduced.
_ENFORCED_AFTER = "3.78.0"

#: (manifest version, key, status at V-1, status at V) for each released
#: manifest up to ``_ENFORCED_AFTER`` that disagrees with the surfaces.
_REPORTED_OLDER: frozenset[tuple[str, str, KeyStatus, KeyStatus]] = frozenset(
    {
        # A new entry form ({pattern, reason}) of an existing key.
        ("3.69.0", "daemon.exclude_paths", KeyStatus.KNOWN, KeyStatus.KNOWN),
        # A new value (auto) of an existing key.
        ("3.71.0", "daemon.transport.relay_source", KeyStatus.KNOWN, KeyStatus.KNOWN),
        # The handler first shipped in v3.77.0; the manifest names v3.76.0.
        (
            "3.76.0",
            "handlers.session_start.workflow_linter_advisor",
            KeyStatus.DEGRADED,
            KeyStatus.DEGRADED,
        ),
        # Read only from its own file, never from the main config.
        ("3.77.0", "release_call", KeyStatus.IGNORED, KeyStatus.IGNORED),
    }
)

_Mismatch = tuple[str, str, KeyStatus, KeyStatus]


def _surface(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((SURFACES_DIR / name).read_text(encoding="utf-8"))
    return data


def _released_surface_versions() -> list[str]:
    versions = [path.stem[1:] for path in SURFACES_DIR.glob("v*.json")]
    return sorted(versions, key=parse_version_tuple)


def _manifest_versions(directory: Path) -> list[str]:
    return [path.stem[1:] for path in directory.glob("v*.yaml")]


def _mismatches(
    directory: Path, version: str, before: dict[str, Any], after: dict[str, Any]
) -> list[_Mismatch]:
    manifest = load_manifest(version, directory)
    assert manifest is not None, f"{directory / f'v{version}.yaml'} did not load"
    found: list[_Mismatch] = []
    for entry in manifest.config_changes.added:
        then, now = key_status(before, entry.key), key_status(after, entry.key)
        if now is KeyStatus.OPAQUE:
            continue
        if now is not KeyStatus.KNOWN or then is KeyStatus.KNOWN:
            found.append((version, entry.key, then, now))
    return found


def _in_preparation(manifest_dir: Path, surfaces: list[str]) -> str | None:
    """The release being prepared: the newest manifest, when it is past every surface.

    Release prep moves the staged manifests into the flat directory before
    ``write_config_surface.py`` copies ``current.json`` to that release's
    file, so in between the newest manifest has no surface of its own and
    ``current.json`` is the one it will get.
    """
    versions = sorted(_manifest_versions(manifest_dir), key=parse_version_tuple)
    if not versions or not surfaces:
        return None
    newest = versions[-1]
    if parse_version_tuple(newest) > parse_version_tuple(surfaces[-1]):
        return newest
    return None


def _released_mismatches(
    newer_than_floor: bool, manifest_dir: Path = _MANIFEST_DIR
) -> list[_Mismatch]:
    surfaces = _released_surface_versions()
    floor = parse_version_tuple(_ENFORCED_AFTER)
    preparing = _in_preparation(manifest_dir, surfaces)
    found: list[_Mismatch] = []
    for version in _manifest_versions(manifest_dir):
        if (parse_version_tuple(version) > floor) is not newer_than_floor:
            continue
        if newer_than_floor and version == preparing:
            found += _mismatches(
                manifest_dir,
                version,
                _surface(surface_file_name(surfaces[-1])),
                _surface(CURRENT_SURFACE_NAME),
            )
            continue
        if newer_than_floor:
            assert version in surfaces, f"release {version} ships no {surface_file_name(version)}"
        if version not in surfaces or surfaces.index(version) == 0:
            continue
        previous = surfaces[surfaces.index(version) - 1]
        found += _mismatches(
            manifest_dir,
            version,
            _surface(surface_file_name(previous)),
            _surface(surface_file_name(version)),
        )
    return found


def test_staged_manifests_add_only_keys_this_tree_adds() -> None:
    staged = unreleased_manifests_dir(_MANIFEST_DIR)
    newest = surface_file_name(_released_surface_versions()[-1])
    found: list[_Mismatch] = []
    for version in _manifest_versions(staged):
        found += _mismatches(staged, version, _surface(newest), _surface(CURRENT_SURFACE_NAME))
    assert found == [], (
        "a staged manifest's added key is not new in this tree (version, key, at the last "
        f"release, here): {found}"
    )


def test_released_manifests_from_the_enforcement_floor_add_their_own_keys() -> None:
    assert _released_mismatches(newer_than_floor=True) == []


def test_older_released_manifests_are_reported() -> None:
    assert set(_released_mismatches(newer_than_floor=False)) == _REPORTED_OLDER


def _write_manifest(directory: Path, version: str, key: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"v{version}.yaml").write_text(
        f'version: "{version}"\n'
        'date: "2000-01-01"\n'
        "breaking: false\n"
        "config_changes:\n"
        "  added:\n"
        f"    - key: {key}\n"
        "      description: a key no release accepts\n",
        encoding="utf-8",
    )


def _bumped(version: str) -> str:
    major, minor, _patch = parse_version_tuple(version)[:3]
    return f"{major}.{minor + 1}.0"


def test_a_release_in_preparation_is_judged_against_this_tree(tmp_path: Path) -> None:
    """Between moving the manifests and writing the surface, current.json stands in.

    Its own fixture: the released-state copy (N326) promotes the staged manifests
    but writes no surface, so this pins the pairing without relying on what is staged.
    """
    newest = _released_surface_versions()[-1]
    preparing = _bumped(newest)
    key = "daemon.no_such_key"
    _write_manifest(tmp_path, preparing, key)
    then = key_status(_surface(surface_file_name(newest)), key)
    now = key_status(_surface(CURRENT_SURFACE_NAME), key)
    assert now not in (KeyStatus.KNOWN, KeyStatus.OPAQUE)
    assert _released_mismatches(newer_than_floor=True, manifest_dir=tmp_path) == [
        (preparing, key, then, now)
    ]


def test_only_the_newest_manifest_may_lack_its_surface(tmp_path: Path) -> None:
    newest = _released_surface_versions()[-1]
    major, minor, patch = parse_version_tuple(newest)[:3]
    skipped = f"{major}.{minor}.{patch + 1}"
    _write_manifest(tmp_path, skipped, "daemon")
    _write_manifest(tmp_path, _bumped(newest), "daemon")
    with pytest.raises(AssertionError, match=f"release {skipped} ships no"):
        _released_mismatches(newer_than_floor=True, manifest_dir=tmp_path)


def test_the_check_sees_the_n798_key() -> None:
    # branches.home was added by v3.74.0; were the walk blind, every test above passes vacuously.
    assert key_status(_surface("v3.73.2.json"), "branches.home") is KeyStatus.UNKNOWN
    assert key_status(_surface("v3.74.0.json"), "branches.home") is KeyStatus.KNOWN
