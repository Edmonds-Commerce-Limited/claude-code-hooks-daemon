"""Whether a config is valid for the release its ``daemon.expected_version`` pins (Plan 00645).

The authority is the pinned release's own config surface
(``config_surfaces/v<pin>.json``, see :mod:`claude_code_hooks_daemon.config.surface`),
never the running release's models: a config the running daemon accepts can
still stop the pinned daemon from starting (N798, ``branches.home`` under a
v3.73.x pin).

Each finding is one of:

- FATAL: a key under a closed node, or a value outside a pinned value set. The
  pinned daemon refuses the config and does not start.
- DEGRADED: a handler name (or event) the pinned release does not know. The
  pinned daemon starts in DEGRADED mode.
- IGNORED: a key under an open node the pinned release does not model. It is
  accepted and has no effect.

A pin with no shipped surface is UNJUDGEABLE: the result says so and holds no
finding. Value TYPES are not judged (pydantic's lax mode accepts ``"7"`` for an
int, which a surface cannot express), so the check can miss a problem but
never invents one.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.config.surface import (
    SURFACES_DIR,
    UNKNOWN_KEYS_DEGRADED,
    resolve_shape,
    surface_file_name,
    union_members,
)

_SEPARATOR: Final[str] = "."
_MAPPING_KINDS: Final[frozenset[str]] = frozenset({"model", "map"})
_UNJUDGED_KINDS: Final[frozenset[str]] = frozenset({"any", "ref"})


class PinVerdict(Enum):
    """What the pinned release does with one part of the config."""

    FATAL = "fatal"
    DEGRADED = "degraded"
    IGNORED = "ignored"


@dataclass(frozen=True)
class PinFinding:
    """One part of the config the pinned release does not accept as written."""

    #: Dotted path, list items as ``[index]``, e.g. ``branches.home``.
    path: str
    verdict: PinVerdict
    detail: str


@dataclass(frozen=True)
class PinCheckResult:
    """The judgement of one config against one pin."""

    pin: str
    #: False when no surface ships for the pin (UNJUDGEABLE); then no findings.
    judgeable: bool
    findings: tuple[PinFinding, ...]

    def _with(self, verdict: PinVerdict) -> tuple[PinFinding, ...]:
        return tuple(f for f in self.findings if f.verdict is verdict)

    @property
    def fatal(self) -> tuple[PinFinding, ...]:
        """The findings that stop the pinned daemon starting."""
        return self._with(PinVerdict.FATAL)

    @property
    def degraded(self) -> tuple[PinFinding, ...]:
        """The findings that start the pinned daemon DEGRADED."""
        return self._with(PinVerdict.DEGRADED)

    @property
    def ignored(self) -> tuple[PinFinding, ...]:
        """The findings the pinned daemon accepts and ignores."""
        return self._with(PinVerdict.IGNORED)


def check_against_pin(
    config: Mapping[str, Any], pin: str, *, surfaces_dir: Path = SURFACES_DIR
) -> PinCheckResult:
    """Judge ``config`` against the surface shipped for release ``pin``.

    Raises:
        ValueError: If ``pin`` is not an X.Y.Z release number.
        json.JSONDecodeError: If the pin's surface file is not JSON.
    """
    path = surfaces_dir / surface_file_name(pin)
    if not path.is_file():
        return PinCheckResult(pin=pin, judgeable=False, findings=())
    surface: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return PinCheckResult(pin=pin, judgeable=True, findings=check_against_surface(config, surface))


def check_against_surface(
    config: Mapping[str, Any], surface: Mapping[str, Any]
) -> tuple[PinFinding, ...]:
    """Every part of ``config`` that ``surface``'s release does not accept, in document order."""
    walk = _ConfigWalk(surface["definitions"])
    return tuple(walk.findings(surface["root"], config, ""))


def _child_path(parent: str, key: object) -> str:
    name = str(key)
    if _SEPARATOR in name:
        name = f'"{name}"'
    return f"{parent}{_SEPARATOR}{name}" if parent else name


def _fits(shape: Mapping[str, Any], value: Any) -> bool:
    """Whether ``value``'s container kind is one ``shape`` can hold (types are not judged)."""
    kind: str = shape["kind"]
    if kind in _UNJUDGED_KINDS:
        return True
    if isinstance(value, dict):
        return kind in _MAPPING_KINDS
    if isinstance(value, list):
        return kind == "list"
    if kind == "model":
        return bool(shape.get("accepts_non_mapping"))
    return kind not in _MAPPING_KINDS and kind != "list"


def _in_value_set(shape: Mapping[str, Any], value: Any) -> bool:
    values: list[Any] = shape["values"]
    if any(v == value and type(v) is type(value) for v in values):
        return True
    return bool(shape.get("case_insensitive")) and (
        isinstance(value, str) and value.strip().upper() in values
    )


class _ConfigWalk:
    def __init__(self, definitions: Mapping[str, Any]) -> None:
        self._definitions = definitions
        self._retired: frozenset[str] = frozenset()

    def findings(self, shape: Mapping[str, Any], value: Any, path: str) -> list[PinFinding]:
        if value is None and shape.get("nullable"):
            return []
        shape = resolve_shape(dict(shape), self._definitions)
        if shape["kind"] == "union":
            return self._union(shape, value, path)
        if not _fits(shape, value) or shape["kind"] in _UNJUDGED_KINDS:
            return []
        kind = shape["kind"]
        if kind == "enum":
            if _in_value_set(shape, value):
                return []
            detail = f"{value!r} is not one of {shape['values']!r}"
            return [PinFinding(path, PinVerdict.FATAL, detail)]
        if kind == "list" and isinstance(value, list):
            found: list[PinFinding] = []
            for index, item in enumerate(value):
                found += self.findings(shape["items"], item, f"{path}[{index}]")
            return found
        if kind == "map" and isinstance(value, dict):
            return self._map(shape, value, path)
        if kind == "model" and isinstance(value, dict):
            return self._model(shape, value, path)
        return []

    def _union(self, shape: Mapping[str, Any], value: Any, path: str) -> list[PinFinding]:
        options = [resolve_shape(dict(o), self._definitions) for o in union_members(shape)]
        candidates = [self.findings(o, value, path) for o in options if _fits(o, value)]
        if not candidates:
            return []
        return min(candidates, key=len)

    def _model(
        self, shape: Mapping[str, Any], value: Mapping[Any, Any], path: str
    ) -> list[PinFinding]:
        degraded_unknowns = shape.get("unknown_keys") == UNKNOWN_KEYS_DEGRADED
        if degraded_unknowns:
            self._retired = frozenset(shape.get("retired_handler_names", ()))
        fields: Mapping[str, Any] = shape["fields"]
        found: list[PinFinding] = []
        for key, child in value.items():
            child_path = _child_path(path, key)
            if key in fields:
                found += self.findings(fields[key], child, child_path)
            elif key in shape.get("obsolete_keys", ()):
                detail = f"{shape['model']} still accepts {key!r}, but it is obsolete and ignored"
                found.append(PinFinding(child_path, PinVerdict.IGNORED, detail))
            elif not shape["open"]:
                detail = f"{shape['model']} has no field {key!r}"
                found.append(PinFinding(child_path, PinVerdict.FATAL, detail))
            elif degraded_unknowns:
                detail = f"{shape['model']} does not know {key!r}"
                found.append(PinFinding(child_path, PinVerdict.DEGRADED, detail))
            else:
                detail = f"{shape['model']} does not model {key!r}; it is ignored"
                found.append(PinFinding(child_path, PinVerdict.IGNORED, detail))
        return found

    def _map(
        self, shape: Mapping[str, Any], value: Mapping[Any, Any], path: str
    ) -> list[PinFinding]:
        reserved: Mapping[str, Any] = shape.get("reserved", {})
        names = shape.get("handler_names")
        found: list[PinFinding] = []
        for key, child in value.items():
            child_path = _child_path(path, key)
            if key in reserved:
                found += self.findings(reserved[key], child, child_path)
            elif names is not None and key not in names and key not in self._retired:
                detail = f"handler {key!r} is unknown to this release"
                found.append(PinFinding(child_path, PinVerdict.DEGRADED, detail))
            else:
                found += self.findings(shape["values"], child, child_path)
        return found
