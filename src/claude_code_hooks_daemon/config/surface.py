"""The config surface: which keys and values one release's models accept.

Plan 00645 (niggle N798). A config is judged against the release its
``daemon.expected_version`` pins, not the release that happens to be running,
so the authority is a per-release snapshot generated from that release's own
models. This module produces the snapshot for the models it is given.

Shape vocabulary (every node is a dict with a ``kind``):

- ``model``: a pydantic model. ``open`` is False only for ``extra="forbid"``,
  the one setting under which an unknown key fails validation; ``allow`` and
  pydantic's default ``ignore`` both accept one silently. ``fields`` maps each
  declared field name to its shape.
- ``map``: a ``dict[str, X]``; ``values`` is X's shape. ``reserved`` names
  keys that hold a different shape (the handler tag filters).
- ``list``: a list, tuple, set or frozenset; ``items`` is the element shape.
- ``enum``: a ``Literal`` or ``Enum`` field; ``values`` is its sorted value set.
- ``scalar``: any other concrete type, named by ``type``.
- ``any``: ``typing.Any``, which accepts everything.
- ``union``: several non-null alternatives in ``options``.
- ``ref``: a model already open on the current path (a recursive model).

A shape that also accepts ``None`` carries ``nullable: true``.

What the surface does NOT capture: a ``model_validator`` that refuses a key
by name (``Config`` refuses ``release_call`` that way) and the handler names
an event accepts, which come from the handler registry rather than the models
and are checked by ``ConfigValidator`` after the models accept the document.
"""

from __future__ import annotations

import json
import types
from enum import Enum
from typing import Annotated, Any, Final, Literal, Union, get_args, get_origin

from pydantic import BaseModel

from claude_code_hooks_daemon.config.models import HandlerConfig, HandlersConfig

#: Bumped when the shape vocabulary above changes incompatibly.
SURFACE_FORMAT_VERSION: Final[int] = 1

#: Keys of a handlers event block that are tag filters, not handler blocks
#: (``HandlersConfig.coerce_handler_configs`` keeps them as lists).
HANDLER_TAG_FILTER_KEYS: Final[tuple[str, ...]] = ("enable_tags", "disable_tags")

_SEQUENCE_ORIGINS: Final[tuple[type, ...]] = (list, tuple, set, frozenset)
_ANY_SHAPE: Final[dict[str, Any]] = {"kind": "any"}


def build_surface(root: type[BaseModel]) -> dict[str, Any]:
    """The surface of ``root`` and every model reachable from its fields."""
    return {
        "surface_format": SURFACE_FORMAT_VERSION,
        "root": _model_shape(root, ()),
    }


def render_surface(surface: dict[str, Any]) -> str:
    """The byte-stable JSON text of a surface: sorted keys, trailing newline."""
    return json.dumps(surface, indent=2, sort_keys=True) + "\n"


def _model_shape(cls: type[BaseModel], path: tuple[type[BaseModel], ...]) -> dict[str, Any]:
    if cls in path:
        return {"kind": "ref", "model": cls.__name__}
    inner = (*path, cls)
    fields: dict[str, Any] = {}
    for name, field in cls.model_fields.items():
        if cls is HandlersConfig:
            fields[name] = _handler_event_shape(inner)
        else:
            fields[name] = _annotation_shape(field.annotation, inner)
    return {
        "kind": "model",
        "model": cls.__name__,
        "open": cls.model_config.get("extra") != "forbid",
        "fields": fields,
    }


def _handler_event_shape(path: tuple[type[BaseModel], ...]) -> dict[str, Any]:
    """One ``handlers.<event>`` block.

    Declared ``dict[str, Any]``, but a before-validator coerces every entry
    except the tag filters into a ``HandlerConfig``, so that is what the
    surface records.
    """
    tag_list = {"kind": "list", "items": {"kind": "scalar", "type": "str"}}
    return {
        "kind": "map",
        "values": _model_shape(HandlerConfig, path),
        "reserved": {key: dict(tag_list) for key in HANDLER_TAG_FILTER_KEYS},
    }


def _annotation_shape(annotation: Any, path: tuple[type[BaseModel], ...]) -> dict[str, Any]:
    origin = get_origin(annotation)
    if origin is Annotated:
        return _annotation_shape(get_args(annotation)[0], path)
    if origin is Union or origin is types.UnionType:
        return _union_shape(get_args(annotation), path)
    if origin is Literal:
        return {"kind": "enum", "values": sorted(str(v) for v in get_args(annotation))}
    if origin is dict:
        args = get_args(annotation)
        value = args[1] if len(args) == 2 else Any
        return {"kind": "map", "values": _annotation_shape(value, path)}
    if origin in _SEQUENCE_ORIGINS:
        elements = [a for a in get_args(annotation) if a is not Ellipsis]
        item = elements[0] if elements else Any
        return {"kind": "list", "items": _annotation_shape(item, path)}
    if annotation is Any:
        return dict(_ANY_SHAPE)
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _model_shape(annotation, path)
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return {"kind": "enum", "values": sorted(str(m.value) for m in annotation)}
    return {"kind": "scalar", "type": getattr(annotation, "__name__", str(annotation))}


def _union_shape(args: tuple[Any, ...], path: tuple[type[BaseModel], ...]) -> dict[str, Any]:
    nullable = type(None) in args
    options = [_annotation_shape(a, path) for a in args if a is not type(None)]
    shape = options[0] if len(options) == 1 else {"kind": "union", "options": options}
    if nullable:
        shape = {**shape, "nullable": True}
    return shape
