"""Whether one release's config surface models a dotted config key (Plan 00645).

A key is written the way the config-changes manifests write it:
``branches.home``, ``handlers.pre_tool_use.tdd_enforcement.options.test_path_map[].mirror``,
``handlers.<event>.<handler>.scope`` (a ``<placeholder>`` segment stands for any
key) and ``lint_on_edit.options.timeouts."GitHub Workflow"`` (a quoted segment
may hold a dot). ``[]`` steps into a list's items.

The surface vocabulary is documented in :mod:`claude_code_hooks_daemon.config.surface`.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import Enum
from typing import Any, Final

from claude_code_hooks_daemon.config.surface import (
    UNKNOWN_KEYS_DEGRADED,
    resolve_shape,
    union_members,
)

_LIST_MARKER: Final[str] = "[]"
_QUOTE: Final[str] = '"'
_SEPARATOR: Final[str] = "."
_PLACEHOLDER_OPEN: Final[str] = "<"
_PLACEHOLDER_CLOSE: Final[str] = ">"


class KeyStatus(Enum):
    """What a release does with a key, from the most accepting to the least."""

    #: The release models the key.
    KNOWN = "known"
    #: The key sits under an open model that does not model it: accepted, unused.
    IGNORED = "ignored"
    #: The path reaches a value the surface does not describe (``any``, a
    #: recursive ``ref``), or placeholders that resolve differently: not judged.
    OPAQUE = "opaque"
    #: A handler name the release does not know: it starts DEGRADED.
    DEGRADED = "degraded"
    #: Under a closed node or a plain value: the release refuses the config.
    UNKNOWN = "unknown"


_ACCEPTANCE_ORDER: Final[tuple[KeyStatus, ...]] = tuple(KeyStatus)


def split_key(key: str) -> list[str]:
    """The segments of a dotted key; a ``[]`` suffix becomes its own segment.

    Raises:
        ValueError: If a segment is empty or a quote is not closed.
    """
    segments: list[str] = []
    position = 0
    while True:
        if key.startswith(_QUOTE, position):
            end = key.find(_QUOTE, position + 1)
            if end < 0:
                raise ValueError(f"config key has an unclosed quote: {key!r}")
            segments.append(key[position + 1 : end])
            position = end + 1
        else:
            end = key.find(_SEPARATOR, position)
            stop = len(key) if end < 0 else end
            name = key[position:stop]
            bare = name.removesuffix(_LIST_MARKER)
            if not bare:
                raise ValueError(f"config key has an empty segment: {key!r}")
            segments.append(bare)
            if name != bare:
                segments.append(_LIST_MARKER)
            position = stop
        if position == len(key):
            return segments
        if key[position] != _SEPARATOR:
            raise ValueError(f"config key has text after a quoted segment: {key!r}")
        position += 1


def key_status(surface: Mapping[str, Any], key: str) -> KeyStatus:
    """What the release whose surface this is does with ``key``.

    Raises:
        ValueError: If ``key`` is malformed (see :func:`split_key`).
    """
    walk = _KeyWalk(surface["definitions"], retired=())
    return walk.status(surface["root"], split_key(key))


def _is_placeholder(segment: str) -> bool:
    return segment.startswith(_PLACEHOLDER_OPEN) and segment.endswith(_PLACEHOLDER_CLOSE)


def _most_accepting(statuses: list[KeyStatus]) -> KeyStatus:
    return min(statuses, key=_ACCEPTANCE_ORDER.index)


class _KeyWalk:
    def __init__(self, definitions: Mapping[str, Any], retired: tuple[str, ...]) -> None:
        self._definitions = definitions
        self._retired = retired

    def status(self, shape: Mapping[str, Any], segments: list[str]) -> KeyStatus:
        if not segments:
            return KeyStatus.KNOWN
        shape = resolve_shape(dict(shape), self._definitions)
        kind = shape["kind"]
        if kind == "model":
            return self._model(shape, segments)
        if kind == "map":
            return self._map(shape, segments)
        if kind == "list":
            if segments[0] != _LIST_MARKER:
                return KeyStatus.UNKNOWN
            return self.status(shape["items"], segments[1:])
        if kind == "union":
            return _most_accepting([self.status(o, segments) for o in union_members(shape)])
        if kind in ("any", "ref"):
            return KeyStatus.OPAQUE
        return KeyStatus.UNKNOWN

    def _model(self, shape: Mapping[str, Any], segments: list[str]) -> KeyStatus:
        head, rest = segments[0], segments[1:]
        fields: Mapping[str, Any] = shape["fields"]
        if shape.get("unknown_keys") == UNKNOWN_KEYS_DEGRADED:
            self._retired = tuple(shape.get("retired_handler_names", ()))
        if _is_placeholder(head):
            found = {self.status(field, rest) for field in fields.values()}
            return found.pop() if len(found) == 1 else KeyStatus.OPAQUE
        if head in fields:
            return self.status(fields[head], rest)
        if head in shape.get("obsolete_keys", ()):
            return KeyStatus.IGNORED
        return KeyStatus.IGNORED if shape["open"] else KeyStatus.UNKNOWN

    def _map(self, shape: Mapping[str, Any], segments: list[str]) -> KeyStatus:
        head, rest = segments[0], segments[1:]
        reserved: Mapping[str, Any] = shape.get("reserved", {})
        if head in reserved:
            return self.status(reserved[head], rest)
        names = shape.get("handler_names")
        if names is not None and not _is_placeholder(head):
            if head not in names and head not in self._retired:
                return KeyStatus.DEGRADED
        values = resolve_shape(dict(shape["values"]), self._definitions)
        if values["kind"] == "any":
            # A map of anything (handler ``options``): its keys are not modelled.
            return KeyStatus.OPAQUE
        return self.status(values, rest)
