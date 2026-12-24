"""The config surface: which keys and values one release's models accept.

Plan 00645 (niggle N798). A config is judged against the release its
``daemon.expected_version`` pins, not the release that happens to be running,
so the authority is a per-release snapshot generated from that release's own
models. This module produces the snapshot for the models it is given.

Shape vocabulary (every node is a dict with a ``kind``):

- ``model``: a pydantic model. ``open`` is False only for ``extra="forbid"``,
  the one setting under which an unknown key fails validation; ``allow`` and
  pydantic's default ``ignore`` both accept one silently. ``fields`` maps each
  key a YAML author writes (the alias where a field has one) to its shape.
- ``map``: a ``dict[str, X]``; ``values`` is X's shape. ``reserved`` names
  keys that hold a different shape (the handler tag filters).
- ``list``: a list, tuple, set or frozenset; ``items`` is the element shape.
- ``enum``: a ``Literal`` or ``Enum`` field; ``values`` is its value set as
  JSON values of their own type (``true`` and ``"True"`` differ), ordered by
  type name and then value.
- ``scalar``: any other concrete type, named by ``type``.
- ``any``: accepts everything.
- ``union``: several non-null alternatives in ``options``, in a fixed order.
- ``ref``: a model already open on the current path (a recursive model).
- ``def``: the shape recorded once under the surface's top-level
  ``definitions``, named by ``def``; markers on the reference apply on top
  (:func:`resolve_shape`). The handler block is the one definition: repeated
  under every event it made up over a third of the file.

Markers that widen a shape, each set where the models accept more than the
declared type says:

- ``nullable: true``: ``None`` is accepted.
- ``case_insensitive: true`` (enum): a string is stripped and upper-cased
  before it is compared with ``values``.
- ``accepts_non_mapping: true`` (model): a non-mapping value is accepted and
  replaced by the defaults.
- ``field_name`` names the Python field where it differs from the key.

Markers that report what the release's validator does after the models:

- ``handler_names`` (a ``handlers.<event>`` map): the handler names the
  release accepts there; any other name starts the daemon DEGRADED.
- ``retired_handler_names`` (the ``handlers`` model): names the release
  accepts under every event (retired handlers), recorded once.
- ``unknown_keys: degraded`` (model): a key the node does not model starts
  the daemon DEGRADED rather than being silently kept.
- ``obsolete_keys`` (model): keys the release's validators accept, ignore and
  warn about. They are not in ``fields``, but a config carrying one is inside
  the surface (an ``IGNORED`` finding, never ``FATAL``). A surface without the
  marker has no such keys.

Those widenings come from ``mode="before"`` validators, which no annotation
shows. Every such validator on a reachable model is listed in
``REVIEWED_COERCIONS`` with how the surface records it; a test fails when one
is added without review, so the surface is never STRICTER than the models.

What the surface does NOT capture: a validator that only NARROWS what is
accepted (``Config`` refusing ``release_call``, the usage-ceiling range check),
and the other business rules ``ConfigValidator`` applies. Both make the
surface more lenient than the release, so a judgement from it can miss a
problem but never invents one. Handler names come from the handler registry,
not the models, so they are recorded only when the caller supplies them.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import types
from collections.abc import Callable, Iterable, Mapping
from enum import Enum
from pathlib import Path
from typing import Annotated, Any, Final, Literal, Union, get_args, get_origin

from pydantic import AliasChoices, BaseModel
from pydantic.fields import FieldInfo

_LOGGER = logging.getLogger(__name__)

#: Bumped when the shape vocabulary above changes incompatibly.
SURFACE_FORMAT_VERSION: Final[int] = 4

#: Where the package ships its surfaces: this source tree's as
#: ``CURRENT_SURFACE_NAME``, each release's as :func:`surface_file_name`.
SURFACES_DIR: Final[Path] = Path(__file__).resolve().parent.parent / "config_surfaces"

#: The surface of this source tree; ``/release`` copies it to the release's file.
CURRENT_SURFACE_NAME: Final[str] = "current.json"

_RELEASE_VERSION: Final[re.Pattern[str]] = re.compile(r"v?(\d+\.\d+\.\d+)")

#: The key under which a ``union`` shape lists its member shapes. It is the
#: JSON-schema word, not a handler block's ``options``; read it through
#: :func:`union_members`.
_UNION_MEMBERS_KEY: Final[str] = "options"

#: The one shape recorded under ``definitions`` (see the ``def`` kind).
_HANDLER_BLOCK_DEF: Final[str] = "HandlerConfig"

#: The model whose fields are the handler event blocks. Models are named, not
#: imported: the backfill (``scripts/release/backfill_config_surfaces.py``)
#: runs this module against an older release's models, where a class this
#: release has (``ScratchConfig``) may not exist.
_HANDLERS_MODEL: Final[str] = "HandlersConfig"

#: Validator modes that can widen what a model accepts beyond its annotations.
_COERCING_MODES: Final[frozenset[str]] = frozenset({"before", "wrap", "plain"})

#: The value of a model node's ``unknown_keys`` marker when a key it does not
#: model is not silently kept but reported by the release's ``ConfigValidator``,
#: which starts the daemon in DEGRADED mode (an unknown ``handlers.<event>``).
UNKNOWN_KEYS_DEGRADED: Final[str] = "degraded"

#: Keys of a handlers event block that are tag filters, not handler blocks
#: (``HandlersConfig.coerce_handler_configs`` keeps them as lists). A release
#: older than the tag filters must be walked with ``handler_tag_filter_keys=()``.
HANDLER_TAG_FILTER_KEYS: Final[tuple[str, ...]] = ("enable_tags", "disable_tags")

#: Every before/wrap validator on a model reachable from ``Config``, keyed by
#: (model, validator), with how the surface accounts for it.
REVIEWED_COERCIONS: Final[dict[tuple[str, str], str]] = {
    ("HandlerConfig", "normalise_scope"): "scope is case_insensitive",
    ("HandlerConfig", "normalise_null_options"): "options is nullable",
    ("HandlersConfig", "fold_aliases"): "old handler names are in handler_names",
    ("HandlersConfig", "coerce_handler_configs"): (
        "event block nullable; handler block accepts_non_mapping"
    ),
    ("DaemonConfig", "reduce_exclude_paths_to_patterns"): (
        "exclude_paths items: string or {pattern, reason}"
    ),
    ("DaemonConfig", "convert_path_to_str"): "Path to str; YAML cannot write a Path",
    ("ScratchConfig", "_keep_malformed_default"): "untracked_default_ttl is any",
    ("ScratchConfig", "_merge_untracked_ttl"): "untracked_ttl is any",
    ("ScratchConfig", "_ignore_obsolete_keys"): (
        "the keys of the removed scratch machinery are accepted and ignored; the surface lists "
        "them as obsolete_keys, so a config carrying one is inside the surface"
    ),
    ("BranchesConfig", "_ignore_removed_evacuation_quiet_minutes"): (
        "the removed evacuation_quiet_minutes is accepted and ignored; the surface lists it "
        "as an obsolete_keys entry, so a config carrying it is inside the surface"
    ),
    ("ScratchSweepConfig", "_ignore_obsolete_auto_apply"): (
        "the obsolete scratch.sweep.auto_apply and max_listed are accepted and ignored; the "
        "surface lists them as obsolete_keys, so a config carrying one is inside the surface"
    ),
    ("UsageCeilingConfig", "require_percent_in_range"): "narrows only",
    ("Config", "refuse_release_call_in_main_config"): "narrows only",
    ("Config", "note_unreasoned_exceptions_under_strict_mode"): "logs only",
}

_SEQUENCE_ORIGINS: Final[tuple[type, ...]] = (list, tuple, set, frozenset)
_ANY_SHAPE: Final[dict[str, Any]] = {"kind": "any"}
_STR_SHAPE: Final[dict[str, Any]] = {"kind": "scalar", "type": "str"}

#: A reasoned exception entry (``config/exception_entries.py``).
_EXCEPTION_ENTRY_SHAPE: Final[dict[str, Any]] = {
    "kind": "model",
    "model": "ExceptionEntry",
    "open": False,
    "fields": {"pattern": _STR_SHAPE, "reason": _STR_SHAPE},
}

_Shape = dict[str, Any]


def _case_insensitive(shape: _Shape) -> _Shape:
    return {**shape, "case_insensitive": True}


def _nullable(shape: _Shape) -> _Shape:
    return {**shape, "nullable": True}


def _any(_shape: _Shape) -> _Shape:
    return dict(_ANY_SHAPE)


def _exception_entries(shape: _Shape) -> _Shape:
    items = _sorted_union([dict(_STR_SHAPE), dict(_EXCEPTION_ENTRY_SHAPE)])
    return {**shape, "items": items}


#: Field-level widenings from ``REVIEWED_COERCIONS``, applied after the
#: annotation's own shape is built.
_FIELD_WIDENINGS: Final[dict[tuple[str, str], Callable[[_Shape], _Shape]]] = {
    ("HandlerConfig", "scope"): _case_insensitive,
    ("HandlerConfig", "options"): _nullable,
    ("DaemonConfig", "exclude_paths"): _exception_entries,
    ("ScratchConfig", "untracked_default_ttl"): _any,
    ("ScratchConfig", "untracked_ttl"): _any,
}


def build_surface(
    root: type[BaseModel],
    *,
    handler_tag_filter_keys: tuple[str, ...] = HANDLER_TAG_FILTER_KEYS,
    handler_names: Mapping[str, Iterable[str]] | None = None,
    retired_handler_names: Iterable[str] = (),
) -> dict[str, Any]:
    """The surface of ``root`` and every model reachable from its fields.

    ``handler_names`` maps a ``handlers`` event key to the handler names the
    release's validator accepts there (see :func:`release_handler_names`).
    When it is given, each named event block records them as
    ``handler_names``, ``retired_handler_names`` (accepted under every
    event) is recorded once on the ``handlers`` node, and that node is
    marked ``unknown_keys: degraded``; without it the surface is models-only.
    """
    walker = _Walker(handler_tag_filter_keys, handler_names, retired_handler_names)
    root_shape = walker.model_shape(root, ())
    return {
        "surface_format": SURFACE_FORMAT_VERSION,
        "definitions": walker.definitions,
        "root": root_shape,
    }


def coercing_validators(root: type[BaseModel]) -> set[tuple[str, str]]:
    """Every (model, validator) that may widen what ``root``'s models accept.

    The before/wrap/plain validators on every model reachable from ``root``
    (handler blocks included). Each must be in ``REVIEWED_COERCIONS``, or a
    surface built from these models may be STRICTER than they are.
    """
    found: set[tuple[str, str]] = set()
    for cls in _reachable_classes(root, set()):
        decorators = cls.__pydantic_decorators__
        for field_name, field_decorator in decorators.field_validators.items():
            if field_decorator.info.mode in _COERCING_MODES:
                found.add((cls.__name__, field_name))
        for model_name, model_decorator in decorators.model_validators.items():
            if model_decorator.info.mode in _COERCING_MODES:
                found.add((cls.__name__, model_name))
    return found


def _reachable_classes(cls: type[BaseModel], seen: set[type[BaseModel]]) -> set[type[BaseModel]]:
    if cls in seen:
        return seen
    seen.add(cls)
    if cls.__name__ == _HANDLERS_MODEL:
        _reachable_classes(_handler_block_class(cls), seen)
    for field in cls.model_fields.values():
        for candidate in _classes_in(field.annotation):
            _reachable_classes(candidate, seen)
    return seen


def _classes_in(annotation: Any) -> list[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    found: list[type[BaseModel]] = []
    for arg in get_args(annotation):
        found.extend(_classes_in(arg))
    return found


def _handler_block_class(handlers_cls: type[BaseModel]) -> type[BaseModel]:
    """The ``HandlerConfig`` beside ``handlers_cls`` in the same release's models."""
    block: type[BaseModel] = getattr(sys.modules[handlers_cls.__module__], _HANDLER_BLOCK_DEF)
    return block


def resolve_shape(shape: dict[str, Any], definitions: Mapping[str, Any]) -> dict[str, Any]:
    """``shape`` itself, or for a ``def`` reference its definition with the reference's markers.

    Raises:
        KeyError: If the reference names no recorded definition.
    """
    if shape["kind"] != "def":
        return shape
    name = shape["def"]
    if name not in definitions:
        raise KeyError(f"config surface has no definition {name!r}")
    markers = {key: value for key, value in shape.items() if key not in ("kind", "def")}
    return {**definitions[name], **markers}


def union_members(shape: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The member shapes of a ``union`` shape, in their recorded order.

    Raises:
        ValueError: If ``shape`` is not a union.
    """
    if shape.get("kind") != "union":
        raise ValueError(f"not a union shape: kind {shape.get('kind')!r}")
    members: list[dict[str, Any]] = shape[_UNION_MEMBERS_KEY]
    return members


def surface_file_name(version: str) -> str:
    """The file name a release's surface ships under, e.g. ``v1.2.3.json``.

    Raises:
        ValueError: If ``version`` is not an X.Y.Z release number.
    """
    match = _RELEASE_VERSION.fullmatch(version)
    if match is None:
        raise ValueError(f"not a release version: {version!r}")
    return f"v{match.group(1)}.json"


def release_handler_names() -> dict[str, list[str]]:
    """Every handler name the running release's ``ConfigValidator`` accepts, per event.

    The validator's own discovery (outside strict mode, as at daemon start),
    plus the aliased old names it exempts; the retired names, accepted under
    every event, are :func:`release_retired_handler_names`. Keyed by
    every ``HandlersConfig`` field, so an event with no handler package
    records an empty list: every name there is unknown to the release.

    Raises whatever the registry raises; :func:`release_surface` is the
    caller that degrades.
    """
    from claude_code_hooks_daemon.config import validator
    from claude_code_hooks_daemon.config.models import HandlersConfig

    # getattr: an older release (walked by the backfill) may predate the aliases.
    aliases: Mapping[str, Mapping[str, str]] = getattr(validator, "HANDLER_KEY_ALIASES", {})
    names: dict[str, list[str]] = {}
    for event in HandlersConfig.model_fields:
        known = set(validator.ConfigValidator.get_available_handlers(event))
        known |= set(aliases.get(event, {}))
        names[event] = sorted(known)
    return names


def release_retired_handler_names() -> list[str]:
    """The retired handler names the running release's validator accepts under any event."""
    from claude_code_hooks_daemon.config import validator

    # getattr: an older release (walked by the backfill) may predate retirement.
    retired: Iterable[str] = getattr(validator, "RETIRED_HANDLERS", ())
    return sorted(set(retired))


def release_surface() -> dict[str, Any]:
    """The surface of the running release: its ``Config`` and its handler names.

    A handler registry that cannot be read is logged and the models-only
    surface returned: a surface with no handler names judges no handler name,
    where a partial list would call a real handler unknown.
    """
    from claude_code_hooks_daemon.config.models import Config
    from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

    try:
        names: dict[str, list[str]] | None = release_handler_names()
    except Exception as exc:
        log_and_continue(
            _LOGGER,
            exc,
            reason="handler registry unreadable; the config surface records no handler names",
        )
        names = None
    if names is None:
        return build_surface(Config)
    return build_surface(
        Config, handler_names=names, retired_handler_names=release_retired_handler_names()
    )


def render_surface(surface: dict[str, Any]) -> str:
    """The byte-stable JSON text of a surface: sorted keys, trailing newline.

    One space of indent keeps a line per value, so two releases' files diff
    line by line, at three quarters of the size of the usual two.
    """
    return json.dumps(surface, indent=1, sort_keys=True) + "\n"


def _author_keys(name: str, field: FieldInfo) -> list[str]:
    """The keys a YAML author may write for one field."""
    alias = field.validation_alias
    if isinstance(alias, str):
        return [alias]
    if isinstance(alias, AliasChoices):
        return [choice for choice in alias.choices if isinstance(choice, str)] or [name]
    if field.alias:
        return [field.alias]
    return [name]


def _value_key(value: Any) -> tuple[str, str]:
    return (type(value).__name__, repr(value))


def _enum_shape(values: list[Any]) -> _Shape:
    plain = [v.value if isinstance(v, Enum) else v for v in values]
    return {"kind": "enum", "values": sorted(plain, key=_value_key)}


def _sorted_union(options: list[_Shape]) -> _Shape:
    ordered = sorted(options, key=lambda option: json.dumps(option, sort_keys=True))
    return {"kind": "union", _UNION_MEMBERS_KEY: ordered}


class _Walker:
    def __init__(
        self,
        handler_tag_filter_keys: tuple[str, ...],
        handler_names: Mapping[str, Iterable[str]] | None,
        retired_handler_names: Iterable[str],
    ) -> None:
        self._tag_filter_keys = handler_tag_filter_keys
        self._handler_names = handler_names
        self._retired_handler_names = sorted(set(retired_handler_names))
        self.definitions: dict[str, _Shape] = {}

    def model_shape(self, cls: type[BaseModel], path: tuple[type[BaseModel], ...]) -> _Shape:
        if cls in path:
            return {"kind": "ref", "model": cls.__name__}
        inner = (*path, cls)
        fields: dict[str, Any] = {}
        for name, field in cls.model_fields.items():
            if cls.__name__ == _HANDLERS_MODEL:
                shape = self._handler_event_shape(cls, name, inner)
            else:
                shape = self._annotation_shape(field.annotation, inner)
            widen = _FIELD_WIDENINGS.get((cls.__name__, name))
            if widen is not None:
                shape = widen(shape)
            for key in _author_keys(name, field):
                fields[key] = shape if key == name else {**shape, "field_name": name}
        shape = {
            "kind": "model",
            "model": cls.__name__,
            "open": cls.model_config.get("extra") != "forbid",
            "fields": fields,
        }
        # Read by name from the class: a release older than the marker has none.
        obsolete = getattr(cls, "OBSOLETE_KEYS", ())
        if obsolete:
            shape["obsolete_keys"] = sorted(obsolete)
        if cls.__name__ == _HANDLERS_MODEL and self._handler_names is not None:
            shape["unknown_keys"] = UNKNOWN_KEYS_DEGRADED
            shape["retired_handler_names"] = list(self._retired_handler_names)
        return shape

    def _handler_event_shape(
        self, handlers_cls: type[BaseModel], event: str, path: tuple[type[BaseModel], ...]
    ) -> _Shape:
        """One ``handlers.<event>`` block.

        Declared ``dict[str, Any]``, but a before-validator turns ``None`` into
        an empty block and every entry except the tag filters into a
        ``HandlerConfig`` (a non-mapping entry into the defaults). That block
        is recorded once, under ``definitions``, and referred to here.
        """
        if _HANDLER_BLOCK_DEF not in self.definitions:
            block_cls = _handler_block_class(handlers_cls)
            self.definitions[_HANDLER_BLOCK_DEF] = self.model_shape(block_cls, path)
        block = {"kind": "def", "def": _HANDLER_BLOCK_DEF, "accepts_non_mapping": True}
        shape: _Shape = {"kind": "map", "values": block, "nullable": True}
        if self._tag_filter_keys:
            tag_list = {"kind": "list", "items": dict(_STR_SHAPE)}
            shape["reserved"] = {key: dict(tag_list) for key in self._tag_filter_keys}
        if self._handler_names is not None and event in self._handler_names:
            shape["handler_names"] = sorted(set(self._handler_names[event]))
        return shape

    def _annotation_shape(self, annotation: Any, path: tuple[type[BaseModel], ...]) -> _Shape:
        origin = get_origin(annotation)
        if origin is Annotated:
            return self._annotation_shape(get_args(annotation)[0], path)
        if origin is Union or origin is types.UnionType:
            return self._union_shape(get_args(annotation), path)
        if origin is Literal:
            return _enum_shape(list(get_args(annotation)))
        if origin is dict:
            args = get_args(annotation)
            value = args[1] if len(args) == 2 else Any
            return {"kind": "map", "values": self._annotation_shape(value, path)}
        if origin in _SEQUENCE_ORIGINS:
            elements = [a for a in get_args(annotation) if a is not Ellipsis]
            item = elements[0] if elements else Any
            return {"kind": "list", "items": self._annotation_shape(item, path)}
        if annotation is Any:
            return dict(_ANY_SHAPE)
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            return self.model_shape(annotation, path)
        if isinstance(annotation, type) and issubclass(annotation, Enum):
            return _enum_shape(list(annotation))
        return {"kind": "scalar", "type": getattr(annotation, "__name__", str(annotation))}

    def _union_shape(self, args: tuple[Any, ...], path: tuple[type[BaseModel], ...]) -> _Shape:
        nullable = type(None) in args
        options = [self._annotation_shape(a, path) for a in args if a is not type(None)]
        shape = options[0] if len(options) == 1 else _sorted_union(options)
        if nullable:
            shape = _nullable(shape)
        return shape
