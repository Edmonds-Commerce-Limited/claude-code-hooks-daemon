"""A key the models accept and ignore as obsolete is inside the surface (Plan 00665).

The loader warns about such a key and drops it, so a config that still carries one loads.
The surface records it as ``obsolete_keys`` on its model node, so a judgement against the
surface agrees with the loader; a key no model knows is still outside.
"""

from __future__ import annotations

import json
from typing import Any

from claude_code_hooks_daemon.config.models import (
    BranchesConfig,
    Config,
    ScratchConfig,
    ScratchSweepConfig,
)
from claude_code_hooks_daemon.config.pin_check import PinVerdict, check_against_surface
from claude_code_hooks_daemon.config.surface import (
    CURRENT_SURFACE_NAME,
    SURFACES_DIR,
    build_surface,
)
from claude_code_hooks_daemon.config.surface_keys import KeyStatus, key_status


def _surface() -> dict[str, Any]:
    return build_surface(Config)


def _verdicts(config: dict[str, Any]) -> dict[str, PinVerdict]:
    return {f.path: f.verdict for f in check_against_surface(config, _surface())}


def test_a_model_declares_its_obsolete_keys() -> None:
    assert "caps" in ScratchConfig.OBSOLETE_KEYS
    assert "auto_apply" in ScratchSweepConfig.OBSOLETE_KEYS
    assert "max_listed" in ScratchSweepConfig.OBSOLETE_KEYS
    assert "evacuation_quiet_minutes" in BranchesConfig.OBSOLETE_KEYS


def test_the_surface_records_the_obsolete_keys_on_the_model_node() -> None:
    root = _surface()["root"]
    scratch = root["fields"]["scratch"]
    assert set(scratch["obsolete_keys"]) == set(ScratchConfig.OBSOLETE_KEYS)
    assert "auto_apply" in scratch["fields"]["sweep"]["obsolete_keys"]


def test_a_model_without_obsolete_keys_records_none() -> None:
    root = _surface()["root"]
    assert "obsolete_keys" not in root


def test_a_config_with_an_obsolete_key_is_inside_the_surface() -> None:
    config = {"scratch": {"caps": {"x": 1}, "sweep": {"auto_apply": True}}}
    verdicts = _verdicts(config)
    assert verdicts["scratch.caps"] is PinVerdict.IGNORED
    assert verdicts["scratch.sweep.auto_apply"] is PinVerdict.IGNORED
    assert PinVerdict.FATAL not in verdicts.values()


def test_an_unknown_key_that_is_not_obsolete_is_still_outside_the_surface() -> None:
    verdicts = _verdicts({"scratch": {"not_a_real_key": 1, "sweep": {"also_not_real": 1}}})
    assert verdicts["scratch.not_a_real_key"] is PinVerdict.FATAL
    assert verdicts["scratch.sweep.also_not_real"] is PinVerdict.FATAL


def test_the_key_status_of_an_obsolete_key_is_ignored_and_an_unknown_one_unknown() -> None:
    surface = _surface()
    assert key_status(surface, "scratch.caps") is KeyStatus.IGNORED
    assert key_status(surface, "scratch.sweep.auto_apply") is KeyStatus.IGNORED
    assert key_status(surface, "scratch.not_a_real_key") is KeyStatus.UNKNOWN


def test_a_surface_without_the_marker_judges_as_before() -> None:
    surface = json.loads((SURFACES_DIR / CURRENT_SURFACE_NAME).read_text("utf-8"))
    surface["root"]["fields"]["scratch"].pop("obsolete_keys")
    findings = check_against_surface({"scratch": {"caps": {}}}, surface)
    assert [f.verdict for f in findings] == [PinVerdict.FATAL]
