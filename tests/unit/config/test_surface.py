"""The config surface walker (Plan 00645 Task 1.1, DESIGN.md "Data source").

A release's config surface is the record of which keys and values that
release's own models accept. Its use is judging a config against an OLDER
pinned release (N798: ``branches.home`` committed beside a v3.73.x pin, which
that daemon refused on restart), so these tests pin the two properties the
judgement depends on: every node says whether it is closed (an unknown key
fails validation) or open (an unknown key is silently kept), and the rendering
is byte-stable so a stored surface can be compared with a regenerated one.
"""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Annotated, Any, Literal

import pytest
from pydantic import BaseModel, ConfigDict, Field

from claude_code_hooks_daemon.config import models
from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.config.surface import (
    HANDLER_TAG_FILTER_KEYS,
    SURFACE_FORMAT_VERSION,
    build_surface,
    render_surface,
)


def _node(surface: dict[str, Any], *path: str) -> dict[str, Any]:
    """The shape at a dotted path of model fields from the surface root."""
    node: dict[str, Any] = surface["root"]
    for key in path:
        node = node["fields"][key]
    return node


def _reachable_models(shape: dict[str, Any], found: dict[str, bool]) -> dict[str, bool]:
    """Every model name in a shape tree, mapped to its ``open`` flag."""
    kind = shape["kind"]
    if kind == "model":
        found[shape["model"]] = shape["open"]
        for child in shape["fields"].values():
            _reachable_models(child, found)
    elif kind == "map":
        _reachable_models(shape["values"], found)
        for child in shape.get("reserved", {}).values():
            _reachable_models(child, found)
    elif kind == "list":
        _reachable_models(shape["items"], found)
    elif kind == "union":
        for child in shape["options"]:
            _reachable_models(child, found)
    return found


@pytest.fixture(scope="module")
def surface() -> dict[str, Any]:
    return build_surface(Config)


class TestRealConfigSurface:
    def test_carries_its_format_version(self, surface: dict[str, Any]) -> None:
        assert surface["surface_format"] == SURFACE_FORMAT_VERSION

    def test_top_level_is_open(self, surface: dict[str, Any]) -> None:
        root = surface["root"]
        assert root["kind"] == "model"
        assert root["model"] == "Config"
        assert root["open"] is True

    def test_branches_is_closed_and_knows_home(self, surface: dict[str, Any]) -> None:
        branches = _node(surface, "branches")
        assert branches["open"] is False
        assert "home" in branches["fields"]
        assert "home_commit" in branches["fields"]

    def test_every_reachable_model_is_open_exactly_when_it_allows_extras(
        self, surface: dict[str, Any]
    ) -> None:
        reachable = _reachable_models(surface["root"], {})
        for name, is_open in reachable.items():
            cls = getattr(models, name)
            assert is_open is (cls.model_config.get("extra") != "forbid"), name

    def test_the_open_nodes_are_the_known_allow_models(self, surface: dict[str, Any]) -> None:
        # DESIGN.md lists nine extra="allow" models. EventHandlersConfig is not
        # reachable from Config (each HandlersConfig event field is a plain
        # dict), so eight appear; the generic test above covers it if it ever
        # becomes reachable.
        reachable = _reachable_models(surface["root"], {})
        open_nodes = {name for name, is_open in reachable.items() if is_open}
        assert open_nodes == {
            "Config",
            "DaemonConfig",
            "HandlersConfig",
            "PluginsConfig",
            "PluginConfig",
            "InputValidationConfig",
            "PayloadCaptureConfig",
            "VerdictLogConfig",
        }
        assert "EventHandlersConfig" not in reachable

    def test_handler_blocks_are_closed_handler_config(self, surface: dict[str, Any]) -> None:
        event = _node(surface, "handlers", "pre_tool_use")
        assert event["kind"] == "map"
        block = event["values"]
        assert block["model"] == "HandlerConfig"
        assert block["open"] is False
        assert set(block["fields"]) == {"enabled", "priority", "scope", "options"}

    def test_handler_tag_filter_keys_are_reserved_lists(self, surface: dict[str, Any]) -> None:
        event = _node(surface, "handlers", "stop")
        assert set(event["reserved"]) == set(HANDLER_TAG_FILTER_KEYS)
        for key in HANDLER_TAG_FILTER_KEYS:
            assert event["reserved"][key]["kind"] == "list"

    def test_handler_options_are_open(self, surface: dict[str, Any]) -> None:
        options = _node(surface, "handlers", "pre_tool_use")["values"]["fields"]["options"]
        assert options == {"kind": "map", "values": {"kind": "any"}}

    def test_handler_scope_records_its_value_set(self, surface: dict[str, Any]) -> None:
        scope = _node(surface, "handlers", "pre_tool_use")["values"]["fields"]["scope"]
        assert scope["kind"] == "enum"
        assert scope["values"] == ["ALL", "MAIN", "SUB"]
        assert scope["nullable"] is True

    def test_literal_field_records_sorted_value_set(self, surface: dict[str, Any]) -> None:
        mode = _node(surface, "branches", "wip", "mode")
        assert mode == {"kind": "enum", "values": ["block", "off", "warn"]}

    def test_str_enum_field_records_its_value_set(self, surface: dict[str, Any]) -> None:
        log_level = _node(surface, "daemon", "log_level")
        assert log_level["values"] == ["CRITICAL", "DEBUG", "ERROR", "INFO", "WARNING"]

    def test_list_of_models(self, surface: dict[str, Any]) -> None:
        projects = _node(surface, "projects")
        assert projects["kind"] == "list"
        assert projects["items"]["model"] == "ProjectConfig"

    def test_map_of_models(self, surface: dict[str, Any]) -> None:
        hosts = _node(surface, "hosts")
        assert hosts["kind"] == "map"
        assert hosts["values"]["model"] == "HostConfig"

    def test_private_attributes_are_not_fields(self, surface: dict[str, Any]) -> None:
        assert not any(key.startswith("_") for key in surface["root"]["fields"])


class TestDeterminism:
    def test_two_builds_render_identically(self) -> None:
        assert render_surface(build_surface(Config)) == render_surface(build_surface(Config))

    def test_rendering_is_sorted_json_with_trailing_newline(self) -> None:
        text = render_surface(build_surface(Config))
        assert text.endswith("\n")
        assert text == json.dumps(json.loads(text), indent=2, sort_keys=True) + "\n"


class _Colour(StrEnum):
    RED = "red"
    BLUE = "blue"


class _Leaf(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = "x"


class _Toy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    count: int = 0
    maybe: int | None = None
    colour: _Colour = _Colour.RED
    picked: Literal["b", "a"] | None = None
    leaves: list[_Leaf] = Field(default_factory=list)
    tagged: dict[str, Literal["y", "x"]] = Field(default_factory=dict)
    loose: dict[str, Any] = Field(default_factory=dict)
    either: int | str = 0
    pair: tuple[str, ...] = ()
    bounded: Annotated[int, Field(ge=0)] = 0


class _DefaultExtra(BaseModel):
    """No ``extra`` set: pydantic ignores unknown keys, so the node is open."""

    value: int = 0


class _Recursive(BaseModel):
    model_config = ConfigDict(extra="forbid")

    child: _Recursive | None = None


class TestWalkerShapes:
    def test_scalar_and_nullable_scalar(self) -> None:
        fields = build_surface(_Toy)["root"]["fields"]
        assert fields["count"] == {"kind": "scalar", "type": "int"}
        assert fields["maybe"] == {"kind": "scalar", "type": "int", "nullable": True}

    def test_enum_and_nullable_literal(self) -> None:
        fields = build_surface(_Toy)["root"]["fields"]
        assert fields["colour"] == {"kind": "enum", "values": ["blue", "red"]}
        assert fields["picked"] == {"kind": "enum", "values": ["a", "b"], "nullable": True}

    def test_containers(self) -> None:
        fields = build_surface(_Toy)["root"]["fields"]
        assert fields["leaves"]["items"]["model"] == "_Leaf"
        assert fields["tagged"] == {"kind": "map", "values": {"kind": "enum", "values": ["x", "y"]}}
        assert fields["loose"] == {"kind": "map", "values": {"kind": "any"}}
        assert fields["pair"] == {"kind": "list", "items": {"kind": "scalar", "type": "str"}}

    def test_annotated_metadata_is_unwrapped(self) -> None:
        bounded = build_surface(_Toy)["root"]["fields"]["bounded"]
        assert bounded == {"kind": "scalar", "type": "int"}

    def test_union_of_non_null_types(self) -> None:
        either = build_surface(_Toy)["root"]["fields"]["either"]
        assert either == {
            "kind": "union",
            "options": [{"kind": "scalar", "type": "int"}, {"kind": "scalar", "type": "str"}],
        }

    def test_default_extra_is_open(self) -> None:
        assert build_surface(_DefaultExtra)["root"]["open"] is True

    def test_recursive_model_is_cut_with_a_reference(self) -> None:
        child = build_surface(_Recursive)["root"]["fields"]["child"]
        assert child == {"kind": "ref", "model": "_Recursive", "nullable": True}
