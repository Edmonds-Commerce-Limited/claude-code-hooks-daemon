"""The config surface walker (Plan 00645 Task 1.1, DESIGN.md "Data source").

A release's config surface is the record of which keys and values that
release's own models accept. Its use is judging a config against an OLDER
pinned release (N798: ``branches.home`` committed beside a v3.73.x pin, which
that daemon refused on restart), so these tests pin three properties the
judgement depends on: every node says whether it is closed (an unknown key
fails validation) or open (an unknown key is silently kept); the surface is
never STRICTER than the models (a value the models accept, through any
before-validator coercion, is inside the recorded shape); and the rendering is
byte-stable so a stored surface can be compared with a regenerated one.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal

import pytest
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from claude_code_hooks_daemon.config import models
from claude_code_hooks_daemon.config.models import Config
from claude_code_hooks_daemon.config.surface import (
    HANDLER_TAG_FILTER_KEYS,
    REVIEWED_COERCIONS,
    SURFACE_FORMAT_VERSION,
    build_surface,
    release_handler_names,
    release_retired_handler_names,
    release_surface,
    render_surface,
    resolve_shape,
)
from claude_code_hooks_daemon.constants.handlers import HANDLER_KEY_ALIASES, RETIRED_HANDLERS

_SCALAR_TYPES: dict[str, tuple[type, ...]] = {
    "str": (str,),
    "int": (int,),
    "float": (int, float),
    "bool": (bool,),
    "Path": (str,),
}


def _node(surface: dict[str, Any], *path: str) -> dict[str, Any]:
    """The shape at a dotted path of model fields from the surface root."""
    node: dict[str, Any] = surface["root"]
    for key in path:
        node = node["fields"][key]
    return node


def _handler_block(surface: dict[str, Any]) -> dict[str, Any]:
    """The one recorded ``HandlerConfig`` block every handler entry refers to."""
    definitions: dict[str, Any] = surface["definitions"]
    return definitions["HandlerConfig"]


def _admits(shape: dict[str, Any], value: Any, definitions: dict[str, Any]) -> bool:
    """Whether ``value`` lies inside ``shape``, honouring every leniency marker.

    A deliberately small reference reading of the shape vocabulary in
    ``config/surface.py``; the Task 2.1 checker must agree with it.
    """
    if value is None and shape.get("nullable"):
        return True
    if shape["kind"] == "def":
        shape = resolve_shape(shape, definitions)
    kind = shape["kind"]
    if kind in ("any", "ref"):
        return True
    if kind == "enum":
        if any(v == value and type(v) is type(value) for v in shape["values"]):
            return True
        if shape.get("case_insensitive") and isinstance(value, str):
            return value.strip().upper() in shape["values"]
        return False
    if kind == "scalar":
        allowed = _SCALAR_TYPES.get(shape["type"])
        if allowed is None:
            return True
        if shape["type"] != "bool" and isinstance(value, bool):
            return False
        return isinstance(value, allowed)
    if kind == "list":
        return isinstance(value, list) and all(
            _admits(shape["items"], v, definitions) for v in value
        )
    if kind == "map":
        if not isinstance(value, dict):
            return False
        reserved = shape.get("reserved", {})
        return all(
            _admits(reserved[k] if k in reserved else shape["values"], v, definitions)
            for k, v in value.items()
        )
    if kind == "union":
        return any(_admits(option, value, definitions) for option in shape["options"])
    if kind == "model":
        if not isinstance(value, dict):
            return bool(shape.get("accepts_non_mapping"))
        for key, child in value.items():
            if key in shape["fields"]:
                if not _admits(shape["fields"][key], child, definitions):
                    return False
            elif not shape["open"]:
                return False
        return True
    raise AssertionError(f"unknown shape kind {kind!r}")


def _surface_models(surface: dict[str, Any]) -> dict[str, bool]:
    """Every model name in a surface (its root and its definitions), mapped to ``open``."""
    found = _reachable_models(surface["root"], {})
    for definition in surface["definitions"].values():
        _reachable_models(definition, found)
    return found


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


def _reachable_classes(cls: type[BaseModel], seen: set[type[BaseModel]]) -> set[type[BaseModel]]:
    """Every model class reachable from ``cls`` by field annotations (and handler blocks)."""
    if cls in seen:
        return seen
    seen.add(cls)
    if cls is models.HandlersConfig:
        _reachable_classes(models.HandlerConfig, seen)
    for field in cls.model_fields.values():
        for candidate in _classes_in(field.annotation):
            _reachable_classes(candidate, seen)
    return seen


def _classes_in(annotation: Any) -> list[type[BaseModel]]:
    from typing import get_args

    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    found: list[type[BaseModel]] = []
    for arg in get_args(annotation):
        found.extend(_classes_in(arg))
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
        reachable = _surface_models(surface)
        for name, is_open in reachable.items():
            if name == "ExceptionEntry":
                continue
            cls = getattr(models, name)
            assert is_open is (cls.model_config.get("extra") != "forbid"), name

    def test_the_open_nodes_are_the_known_allow_models(self, surface: dict[str, Any]) -> None:
        # Nine models set extra="allow". EventHandlersConfig is not reachable
        # from Config (each HandlersConfig event field is a plain dict), so
        # eight appear; the generic test above covers it if it ever becomes
        # reachable.
        reachable = _surface_models(surface)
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
        assert event["values"] == {
            "kind": "def",
            "def": "HandlerConfig",
            "accepts_non_mapping": True,
        }
        block = _handler_block(surface)
        assert block["model"] == "HandlerConfig"
        assert block["open"] is False
        assert set(block["fields"]) == {"enabled", "priority", "scope", "options"}

    def test_handler_tag_filter_keys_are_reserved_lists(self, surface: dict[str, Any]) -> None:
        event = _node(surface, "handlers", "stop")
        assert set(event["reserved"]) == set(HANDLER_TAG_FILTER_KEYS)
        for key in HANDLER_TAG_FILTER_KEYS:
            assert event["reserved"][key]["kind"] == "list"

    def test_tag_filters_can_be_left_out_for_an_older_release(self) -> None:
        event = build_surface(Config, handler_tag_filter_keys=())["root"]["fields"]["handlers"]
        assert "reserved" not in event["fields"]["stop"]

    def test_handler_options_are_open(self, surface: dict[str, Any]) -> None:
        options = _handler_block(surface)["fields"]["options"]
        assert options["kind"] == "map"
        assert options["values"] == {"kind": "any"}

    def test_handler_scope_records_its_value_set(self, surface: dict[str, Any]) -> None:
        scope = _handler_block(surface)["fields"]["scope"]
        assert scope["kind"] == "enum"
        assert scope["values"] == ["ALL", "MAIN", "SUB"]
        assert scope["nullable"] is True
        assert scope["case_insensitive"] is True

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


class TestDefinitions:
    """The handler block is recorded once and referred to (Task 1.2).

    Repeated under every event it made up over a third of the shipped file.
    """

    def test_the_handler_block_is_recorded_once(self, surface: dict[str, Any]) -> None:
        assert set(surface["definitions"]) == {"HandlerConfig"}
        rendered = render_surface(surface)
        assert rendered.count('"model": "HandlerConfig"') == 1

    def test_resolving_a_reference_keeps_its_markers(self, surface: dict[str, Any]) -> None:
        reference = _node(surface, "handlers", "stop")["values"]
        resolved = resolve_shape(reference, surface["definitions"])
        assert resolved == {**_handler_block(surface), "accepts_non_mapping": True}

    def test_resolving_a_plain_shape_returns_it(self, surface: dict[str, Any]) -> None:
        branches = _node(surface, "branches")
        assert resolve_shape(branches, surface["definitions"]) is branches

    def test_an_unknown_definition_fails_loudly(self) -> None:
        with pytest.raises(KeyError, match="NoSuchModel"):
            resolve_shape({"kind": "def", "def": "NoSuchModel"}, {})


# Each case is a value the models accept only through a before-validator
# coercion. ``_admits`` must find it inside the recorded surface, or the
# surface would report a working config as FATAL.
_COERCED_DOCUMENTS: list[tuple[str, dict[str, Any]]] = [
    ("scope lower case", {"handlers": {"pre_tool_use": {"destructive_git": {"scope": "main"}}}}),
    ("scope padded", {"handlers": {"pre_tool_use": {"destructive_git": {"scope": " Sub "}}}}),
    ("null options", {"handlers": {"pre_tool_use": {"destructive_git": {"options": None}}}}),
    ("non-mapping handler block", {"handlers": {"pre_tool_use": {"destructive_git": True}}}),
    ("null event block", {"handlers": {"stop": None}}),
    (
        "reasoned exclude_paths entry",
        {
            "daemon": {
                "exclude_paths": [
                    "legacy/**",
                    {"pattern": "vendor/**", "reason": "third-party code we do not edit"},
                ]
            }
        },
    ),
    ("malformed default ttl", {"scratch": {"untracked_default_ttl": "soon"}}),
    ("non-mapping untracked_ttl", {"scratch": {"untracked_ttl": "weekly"}}),
    ("bad untracked_ttl value", {"scratch": {"untracked_ttl": {"logs": "later"}}}),
]


class TestHandlerNames:
    """Each event's known handler names (Task 1.1b).

    An unknown handler name passes the models; the release's
    ``ConfigValidator`` then reports it and the daemon starts DEGRADED. So
    the names come from the handler registry, not the models, and they are
    recorded only when the caller supplies them.
    """

    def test_names_are_absent_unless_supplied(self, surface: dict[str, Any]) -> None:
        handlers = _node(surface, "handlers")
        assert "unknown_keys" not in handlers
        assert "handler_names" not in handlers["fields"]["pre_tool_use"]

    def test_supplied_names_are_recorded_sorted_per_event(self) -> None:
        built = build_surface(Config, handler_names={"pre_tool_use": ["b_gate", "a_gate"]})
        handlers = built["root"]["fields"]["handlers"]
        assert handlers["fields"]["pre_tool_use"]["handler_names"] == ["a_gate", "b_gate"]
        assert "handler_names" not in handlers["fields"]["stop"]

    def test_an_unknown_event_key_is_marked_degraded_when_names_are_supplied(self) -> None:
        built = build_surface(Config, handler_names={"pre_tool_use": []})
        assert built["root"]["fields"]["handlers"]["unknown_keys"] == "degraded"

    def test_release_names_come_from_the_registry(self) -> None:
        names = release_handler_names()
        assert set(names) == set(models.HandlersConfig.model_fields)
        assert "destructive_git" in names["pre_tool_use"]
        assert "guard_config_commit_gate" in names["pre_tool_use"]
        assert "destructive_git" not in names["stop"]

    def test_release_names_include_aliases(self) -> None:
        names = release_handler_names()
        for event, aliases in HANDLER_KEY_ALIASES.items():
            assert set(aliases) <= set(names[event])

    def test_retired_names_are_recorded_once_on_the_handlers_node(self) -> None:
        handlers = release_surface()["root"]["fields"]["handlers"]
        assert handlers["retired_handler_names"] == sorted(set(RETIRED_HANDLERS))
        assert handlers["retired_handler_names"] == release_retired_handler_names()
        for event in handlers["fields"].values():
            assert not set(RETIRED_HANDLERS) & set(event.get("handler_names", []))

    def test_retired_names_are_absent_from_a_models_only_surface(
        self, surface: dict[str, Any]
    ) -> None:
        assert "retired_handler_names" not in _node(surface, "handlers")

    def test_release_names_are_sorted_and_unique(self) -> None:
        names = release_handler_names()
        for event_names in names.values():
            assert event_names == sorted(set(event_names))

    def test_the_release_surface_carries_the_registry_names(self) -> None:
        handlers = release_surface()["root"]["fields"]["handlers"]
        assert handlers["unknown_keys"] == "degraded"
        assert "destructive_git" in handlers["fields"]["pre_tool_use"]["handler_names"]

    def test_a_registry_failure_degrades_to_the_models_only_surface(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        from claude_code_hooks_daemon.config.validator import ConfigValidator

        def _broken(_event: str) -> list[str]:
            raise RuntimeError("handler package failed to import")

        monkeypatch.setattr(ConfigValidator, "get_available_handlers", staticmethod(_broken))
        with caplog.at_level(logging.WARNING):
            built = release_surface()
        assert "handler package failed to import" in caplog.text
        assert built == build_surface(Config)


class TestNeverStricterThanTheModels:
    @pytest.mark.parametrize(
        "document", [doc for _, doc in _COERCED_DOCUMENTS], ids=[n for n, _ in _COERCED_DOCUMENTS]
    )
    def test_a_coerced_value_the_models_accept_is_inside_the_surface(
        self, surface: dict[str, Any], document: dict[str, Any]
    ) -> None:
        Config.model_validate(document)
        assert _admits(surface["root"], document, surface["definitions"])

    def test_a_value_outside_a_closed_node_is_still_outside(self, surface: dict[str, Any]) -> None:
        definitions = surface["definitions"]
        assert not _admits(surface["root"], {"branches": {"no_such_key": 1}}, definitions)
        bad_scope = {"handlers": {"pre_tool_use": {"x": {"scope": "nobody"}}}}
        assert not _admits(surface["root"], bad_scope, definitions)

    def test_every_coercing_validator_has_been_reviewed(self) -> None:
        # A new mode="before"/"wrap"/"plain" validator can widen what the
        # models accept beyond the declared types. It fails here until it is
        # added to REVIEWED_COERCIONS with how the surface records it.
        found: set[tuple[str, str]] = set()
        for cls in _reachable_classes(Config, set()):
            decorators = cls.__pydantic_decorators__
            modes = [(n, d.info.mode) for n, d in decorators.field_validators.items()]
            modes += [(n, d.info.mode) for n, d in decorators.model_validators.items()]
            for name, mode in modes:
                if mode in ("before", "wrap", "plain"):
                    found.add((cls.__name__, name))
        assert found == set(REVIEWED_COERCIONS)


class TestDeterminism:
    def test_rendering_is_byte_identical_under_different_hash_seeds(self) -> None:
        program = (
            "import sys\n"
            "from claude_code_hooks_daemon.config.models import Config\n"
            "from claude_code_hooks_daemon.config.surface import build_surface, render_surface\n"
            "sys.stdout.write(render_surface(build_surface(Config)))\n"
        )
        outputs = []
        for seed in ("1", "4242"):
            env = {**os.environ, "PYTHONHASHSEED": seed}
            result = subprocess.run(
                [sys.executable, "-c", program],
                capture_output=True,
                check=True,
                env=env,
                cwd=Path(__file__).resolve().parents[3],
            )
            outputs.append(result.stdout)
        assert outputs[0] == outputs[1]
        assert outputs[0].endswith(b"\n")

    def test_union_member_order_does_not_change_the_surface(self) -> None:
        class _IntFirst(BaseModel):
            either: int | str = 0

        class _StrFirst(BaseModel):
            either: str | int = 0

        first = build_surface(_IntFirst)["root"]["fields"]["either"]
        second = build_surface(_StrFirst)["root"]["fields"]["either"]
        assert first == second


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
    bounded: int = Field(default=0, ge=0)
    nested: list[Annotated[int, Field(ge=0)]] = Field(default_factory=list)
    flag_true: Literal[True] = True
    word_true: Literal["True"] = "True"
    mixed: Literal[2, "1", False] = 2


class _DefaultExtra(BaseModel):
    """No ``extra`` set: pydantic ignores unknown keys, so the node is open."""

    value: int = 0


class _Recursive(BaseModel):
    model_config = ConfigDict(extra="forbid")

    child: _Recursive | None = None


class _Aliased(BaseModel):
    model_config = ConfigDict(extra="forbid")

    python_name: int = Field(default=0, alias="yaml-name")
    chosen: int = Field(default=0, validation_alias=AliasChoices("first-key", "second-key"))
    plain: int = 0


class TestWalkerShapes:
    def test_scalar_and_nullable_scalar(self) -> None:
        fields = build_surface(_Toy)["root"]["fields"]
        assert fields["count"] == {"kind": "scalar", "type": "int"}
        assert fields["maybe"] == {"kind": "scalar", "type": "int", "nullable": True}

    def test_enum_and_nullable_literal(self) -> None:
        fields = build_surface(_Toy)["root"]["fields"]
        assert fields["colour"] == {"kind": "enum", "values": ["blue", "red"]}
        assert fields["picked"] == {"kind": "enum", "values": ["a", "b"], "nullable": True}

    def test_literal_values_keep_their_type(self) -> None:
        fields = build_surface(_Toy)["root"]["fields"]
        assert fields["flag_true"]["values"] == [True]
        assert fields["word_true"]["values"] == ["True"]
        rendered = json.loads(render_surface(build_surface(_Toy)))["root"]["fields"]
        assert rendered["flag_true"]["values"] != rendered["word_true"]["values"]

    def test_mixed_literal_value_set_has_a_stable_order(self) -> None:
        assert build_surface(_Toy)["root"]["fields"]["mixed"]["values"] == [False, 2, "1"]

    def test_containers(self) -> None:
        fields = build_surface(_Toy)["root"]["fields"]
        assert fields["leaves"]["items"]["model"] == "_Leaf"
        assert fields["tagged"] == {"kind": "map", "values": {"kind": "enum", "values": ["x", "y"]}}
        assert fields["loose"] == {"kind": "map", "values": {"kind": "any"}}
        assert fields["pair"] == {"kind": "list", "items": {"kind": "scalar", "type": "str"}}

    def test_field_metadata_does_not_change_the_shape(self) -> None:
        bounded = build_surface(_Toy)["root"]["fields"]["bounded"]
        assert bounded == {"kind": "scalar", "type": "int"}
        nested = build_surface(_Toy)["root"]["fields"]["nested"]
        assert nested == {"kind": "list", "items": {"kind": "scalar", "type": "int"}}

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

    def test_keys_are_the_ones_a_yaml_author_writes(self) -> None:
        fields = build_surface(_Aliased)["root"]["fields"]
        assert set(fields) == {"yaml-name", "first-key", "second-key", "plain"}
        assert fields["yaml-name"]["field_name"] == "python_name"
        assert fields["first-key"]["field_name"] == "chosen"
        assert "field_name" not in fields["plain"]
