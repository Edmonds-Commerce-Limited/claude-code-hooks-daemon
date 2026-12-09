"""Judging a config against the release its ``daemon.expected_version`` pins (Plan 00645 Task 2.1)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from claude_code_hooks_daemon.config.pin_check import (
    PinFinding,
    PinVerdict,
    check_against_pin,
    check_against_surface,
)
from claude_code_hooks_daemon.config.surface import CURRENT_SURFACE_NAME, SURFACES_DIR

_STR: dict[str, Any] = {"kind": "scalar", "type": "str"}


def _surface() -> dict[str, Any]:
    handler_block = {
        "kind": "model",
        "model": "HandlerConfig",
        "open": False,
        "fields": {
            "enabled": {"kind": "scalar", "type": "bool"},
            "scope": {"kind": "enum", "values": ["MAIN", "SUB"], "case_insensitive": True},
            "options": {"kind": "map", "values": {"kind": "any"}, "nullable": True},
        },
    }
    event = {
        "kind": "map",
        "nullable": True,
        "values": {"kind": "def", "def": "HandlerConfig", "accepts_non_mapping": True},
        "reserved": {"enable_tags": {"kind": "list", "items": dict(_STR)}},
        "handler_names": ["sed_blocker"],
    }
    return {
        "surface_format": 4,
        "definitions": {"HandlerConfig": handler_block},
        "root": {
            "kind": "model",
            "model": "Config",
            "open": True,
            "fields": {
                "branches": {
                    "kind": "model",
                    "model": "BranchesConfig",
                    "open": False,
                    "fields": {
                        "mode": {"kind": "enum", "values": ["off", "on"]},
                        "paths": {
                            "kind": "list",
                            "items": {
                                "kind": "union",
                                "options": [
                                    dict(_STR),
                                    {
                                        "kind": "model",
                                        "model": "Entry",
                                        "open": False,
                                        "fields": {"pattern": dict(_STR), "reason": dict(_STR)},
                                    },
                                ],
                            },
                        },
                        "count": {"kind": "scalar", "type": "int", "nullable": True},
                    },
                },
                "handlers": {
                    "kind": "model",
                    "model": "HandlersConfig",
                    "open": True,
                    "unknown_keys": "degraded",
                    "retired_handler_names": ["old_guard"],
                    "fields": {"pre_tool_use": event},
                },
            },
        },
    }


def _verdicts(config: dict[str, Any]) -> list[tuple[str, PinVerdict]]:
    return [(f.path, f.verdict) for f in check_against_surface(config, _surface())]


class TestCheckAgainstSurface:
    def test_a_config_inside_the_surface_has_no_findings(self) -> None:
        config = {
            "branches": {"mode": "on", "paths": ["a/**", {"pattern": "b", "reason": "r"}]},
            "handlers": {"pre_tool_use": {"sed_blocker": {"enabled": True}}},
        }
        assert _verdicts(config) == []

    def test_an_unknown_key_under_a_closed_node_is_fatal(self) -> None:
        assert _verdicts({"branches": {"home": ["main"]}}) == [("branches.home", PinVerdict.FATAL)]

    def test_a_value_outside_the_value_set_is_fatal(self) -> None:
        findings = check_against_surface({"branches": {"mode": "auto"}}, _surface())
        assert [(f.path, f.verdict) for f in findings] == [("branches.mode", PinVerdict.FATAL)]
        assert "auto" in findings[0].detail

    def test_an_unknown_key_under_an_open_node_is_ignored(self) -> None:
        assert _verdicts({"scratch": {"ttl": 3}}) == [("scratch", PinVerdict.IGNORED)]

    def test_an_unknown_handler_name_is_degraded(self) -> None:
        config = {"handlers": {"pre_tool_use": {"new_guard": {"enabled": True}}}}
        assert _verdicts(config) == [("handlers.pre_tool_use.new_guard", PinVerdict.DEGRADED)]

    def test_an_unknown_event_is_degraded(self) -> None:
        assert _verdicts({"handlers": {"teleport": {}}}) == [
            ("handlers.teleport", PinVerdict.DEGRADED)
        ]

    def test_retired_names_and_tag_filters_are_known(self) -> None:
        config = {"handlers": {"pre_tool_use": {"old_guard": {}, "enable_tags": ["x"]}}}
        assert _verdicts(config) == []

    def test_an_unknown_field_in_a_known_handler_is_fatal(self) -> None:
        config = {"handlers": {"pre_tool_use": {"sed_blocker": {"priority": 5}}}}
        assert _verdicts(config) == [
            ("handlers.pre_tool_use.sed_blocker.priority", PinVerdict.FATAL)
        ]

    @pytest.mark.parametrize(
        "config",
        [
            {"handlers": {"pre_tool_use": {"sed_blocker": {"scope": " main "}}}},
            {"handlers": {"pre_tool_use": {"sed_blocker": {"options": None}}}},
            {"handlers": {"pre_tool_use": {"sed_blocker": {"options": {"anything": 1}}}}},
            {"handlers": {"pre_tool_use": {"sed_blocker": True}}},
            {"handlers": {"pre_tool_use": None}},
            {"branches": {"count": None}},
            {"branches": {"count": "7"}},
        ],
    )
    def test_widening_markers_are_honoured(self, config: dict[str, Any]) -> None:
        assert _verdicts(config) == []

    def test_a_list_item_outside_every_union_option_is_fatal(self) -> None:
        config = {"branches": {"paths": [{"pattern": "b", "why": "r"}]}}
        assert _verdicts(config) == [("branches.paths[0].why", PinVerdict.FATAL)]

    def test_every_finding_is_reported(self) -> None:
        config = {"branches": {"home": [], "home_commit": False}, "scratch": {}}
        assert _verdicts(config) == [
            ("branches.home", PinVerdict.FATAL),
            ("branches.home_commit", PinVerdict.FATAL),
            ("scratch", PinVerdict.IGNORED),
        ]


class TestCheckAgainstPin:
    def test_n798_branches_home_at_v3_73_1_is_fatal(self) -> None:
        config = {"daemon": {"expected_version": "3.73.1"}, "branches": {"home": ["main"]}}
        result = check_against_pin(config, "3.73.1")
        assert result.judgeable is True
        assert [f.path for f in result.fatal] == ["branches.home"]

    def test_branches_home_at_v3_74_0_passes(self) -> None:
        config = {"daemon": {"expected_version": "3.74.0"}, "branches": {"home": ["main"]}}
        result = check_against_pin(config, "v3.74.0")
        assert result.findings == ()

    def test_a_pin_with_no_surface_is_unjudgeable(self) -> None:
        result = check_against_pin({"branches": {"home": []}}, "3.1.0")
        assert result.judgeable is False
        assert result.findings == ()

    def test_a_malformed_pin_is_refused(self) -> None:
        with pytest.raises(ValueError, match="release version"):
            check_against_pin({}, "latest")

    def test_the_surfaces_directory_can_be_named(self, tmp_path: Path) -> None:
        (tmp_path / "v9.9.9.json").write_text(json.dumps(_surface()), encoding="utf-8")
        result = check_against_pin({"branches": {"mode": "auto"}}, "9.9.9", surfaces_dir=tmp_path)
        assert result.fatal == (
            PinFinding("branches.mode", PinVerdict.FATAL, result.fatal[0].detail),
        )

    def test_this_projects_own_config_is_inside_the_current_surface(self) -> None:
        repo = Path(__file__).resolve().parents[3]
        config = yaml.safe_load((repo / ".claude" / "hooks-daemon.yaml").read_text("utf-8"))
        surface = json.loads((SURFACES_DIR / CURRENT_SURFACE_NAME).read_text("utf-8"))
        findings = check_against_surface(config, surface)
        bad = [f for f in findings if f.verdict is not PinVerdict.IGNORED]
        assert bad == []
