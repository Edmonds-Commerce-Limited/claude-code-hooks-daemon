"""Reading one dotted config key against a release's surface (Plan 00645 Task 1.4).

``key_status`` answers "does this release model this key" for the manifest
cross-check and, later, for every advisory that suggests a key (Task 3.1).
"""

from __future__ import annotations

from typing import Any

import pytest

from claude_code_hooks_daemon.config.surface_keys import KeyStatus, key_status, split_key

_STR: dict[str, Any] = {"kind": "scalar", "type": "str"}


def _surface() -> dict[str, Any]:
    handler_block = {
        "kind": "model",
        "model": "HandlerConfig",
        "open": False,
        "fields": {
            "enabled": {"kind": "scalar", "type": "bool"},
            "options": {"kind": "map", "values": {"kind": "any"}, "nullable": True},
        },
    }
    event = {
        "kind": "map",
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
                        "default": dict(_STR),
                        "maps": {
                            "kind": "list",
                            "items": {
                                "kind": "model",
                                "model": "Entry",
                                "open": False,
                                "fields": {"mirror": {"kind": "scalar", "type": "bool"}},
                            },
                        },
                        "either": {
                            "kind": "union",
                            "options": [
                                dict(_STR),
                                {
                                    "kind": "model",
                                    "model": "Inner",
                                    "open": False,
                                    "fields": {"depth": dict(_STR)},
                                },
                            ],
                        },
                        "loop": {"kind": "ref", "model": "BranchesConfig"},
                    },
                },
                "handlers": {
                    "kind": "model",
                    "model": "HandlersConfig",
                    "open": True,
                    "unknown_keys": "degraded",
                    "retired_handler_names": ["old_guard"],
                    "fields": {"pre_tool_use": event, "stop": dict(event, handler_names=[])},
                },
                "free": {"kind": "map", "values": {"kind": "scalar", "type": "int"}},
            },
        },
    }


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("branches.default", KeyStatus.KNOWN),
        ("branches", KeyStatus.KNOWN),
        ("branches.home", KeyStatus.UNKNOWN),
        ("scratch", KeyStatus.IGNORED),
        ("scratch.ttl", KeyStatus.IGNORED),
        ("branches.default.deeper", KeyStatus.UNKNOWN),
        ("branches.maps[].mirror", KeyStatus.KNOWN),
        ("branches.maps[].other", KeyStatus.UNKNOWN),
        ("branches.either.depth", KeyStatus.KNOWN),
        ("branches.either.other", KeyStatus.UNKNOWN),
        ("branches.loop.default", KeyStatus.OPAQUE),
        ("handlers.pre_tool_use.sed_blocker", KeyStatus.KNOWN),
        ("handlers.pre_tool_use.sed_blocker.enabled", KeyStatus.KNOWN),
        ("handlers.pre_tool_use.sed_blocker.priority", KeyStatus.UNKNOWN),
        ("handlers.pre_tool_use.old_guard", KeyStatus.KNOWN),
        ("handlers.pre_tool_use.enable_tags", KeyStatus.KNOWN),
        ("handlers.pre_tool_use.new_guard", KeyStatus.DEGRADED),
        ("handlers.stop.sed_blocker", KeyStatus.DEGRADED),
        ("handlers.pre_tool_use.sed_blocker.options.mode", KeyStatus.OPAQUE),
        ("handlers.<event>.<handler>.enabled", KeyStatus.KNOWN),
        ("handlers.<event>.<handler>.scope", KeyStatus.UNKNOWN),
        ('free."GitHub Workflow"', KeyStatus.KNOWN),
    ],
)
def test_key_status(key: str, expected: KeyStatus) -> None:
    assert key_status(_surface(), key) is expected


def test_a_map_with_no_handler_names_takes_any_name() -> None:
    surface = _surface()
    del surface["root"]["fields"]["handlers"]["fields"]["pre_tool_use"]["handler_names"]
    assert key_status(surface, "handlers.pre_tool_use.new_guard") is KeyStatus.KNOWN


def test_split_key_keeps_quoted_segments_and_list_markers() -> None:
    assert split_key('a.b[].c."x.y"') == ["a", "b", "[]", "c", "x.y"]


@pytest.mark.parametrize("key", ["", "a..b", 'a."b', "[]"])
def test_split_key_rejects_malformed_keys(key: str) -> None:
    with pytest.raises(ValueError, match="config key"):
        split_key(key)
