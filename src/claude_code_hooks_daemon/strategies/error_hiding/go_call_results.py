"""Whether the last result of a Go call is known to be no error (GitHub #335).

Without a type checker the name of a function says nothing about its results. Two sources do:
a list of functions of the standard library, and the declarations in the package's own folder.
A call that neither knows, one declared twice with an error once, and one into an imported
package stay unknown. So does a method, unless the function around the call shows that its
receiver is of a type that declares it: other types have methods of the same name.
"""

import logging
import re
from collections import defaultdict
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

#: How much of a package is read; past it the package counts as not known.
MAX_PACKAGE_BYTES: Final[int] = 4 * 1024 * 1024

#: Functions whose last result is a flag, a number or a text.
_NO_ERROR_LAST: Final[frozenset[str]] = frozenset(
    {
        *(f"{package}.{name}" for package in ("strings", "bytes") for name in ("Cut", "CutPrefix")),
        *(f"{package}.CutSuffix" for package in ("strings", "bytes")),
        *(f"slices.{name}" for name in ("BinarySearch", "BinarySearchFunc")),
        *(
            f"utf8.{name}"
            for name in (
                "DecodeRune",
                "DecodeRuneInString",
                "DecodeLastRune",
                "DecodeLastRuneInString",
            )
        ),
        *(f"math.{name}" for name in ("Frexp", "Lgamma", "Modf", "Sincos")),
        "debug.ReadBuildInfo",
        "filepath.Split",
        "os.LookupEnv",
        "path.Split",
        "runtime.Caller",
        "sort.Find",
    }
)

_OPENERS: Final = "([{"
_CLOSERS: Final = ")]}"
_PACKAGE_CLAUSE: Final = re.compile(r"^\s*package\s+\w+", re.MULTILINE)
_IMPORTS: Final = re.compile(r"^\s*import\s*(?:\((?P<block>[^)]*)\)|(?P<single>[^\n]*))", re.M)
_IMPORT: Final = re.compile(r"(?:(?P<alias>[\w.]+)\s+)?\"(?P<path>[^\"\n]+)\"")
_MAJOR_VERSION: Final = re.compile(r"v[0-9]+")
_FUNC: Final = re.compile(r"^func\b\s*", re.MULTILINE)
_NAME: Final = re.compile(r"\s*(\w+)\s*")
_ERROR_TYPE: Final = re.compile(r"\berr|Err|error")
#: The type name in a receiver: ``(c *Cache[K])`` or ``(*Cache)``.
_RECEIVER: Final = re.compile(r"\(\s*(?:\w+\s+)?\*?\s*(\w+)\s*(?:\[[^\]]*\]\s*)?\)")


def _receiver_type(name: str, scope: str) -> str | None:
    """The one type the function text ``scope`` gives the variable ``name``, or None.

    None as well when any binding of the name is one this does not read, or another type.
    """
    also = r"(?:[ \t]*,[ \t]*\w+)*"
    typed = re.compile(
        rf"(?P<shown>[(,]\s*|\bvar[ \t]+)?(?<![\w.]){name}{also}[ \t]+(?P<type>[^\s,(){{}}=:;]+)"
    )
    made = re.compile(rf"(?<![\w.,]){name}[ \t]*:=[ \t]*&?(?P<type>\w+)(?:\[[^\]]*\])?\{{")
    types: set[str] = set()
    for found in typed.finditer(scope):
        if not found.group("type")[0].isalpha() and found.group("type")[0] not in "*[_":
            continue
        if found.group("shown") is None:
            return None
        types.add(found.group("type").removeprefix("*").partition("[")[0])
    literals = [found.span() for found in made.finditer(scope)]
    types.update(found.group("type") for found in made.finditer(scope))
    for found in re.finditer(rf"(?<![\w.]){name}{also}[ \t]*:=", scope):
        if not any(start <= found.start() < end for start, end in literals):
            return None
    group = r"\bvar[ \t]*\((?:[^()]|\([^()]*\))*"
    untyped = rf"(?:\bvar\b[^=\n]*|{group})(?<![\w.]){name}{also}[ \t]*="
    if re.search(untyped, scope) is not None:
        return None
    return next(iter(types)) if len(types) == 1 else None


class PackageResults:
    """The calls whose last result is known to be no error, in one text of a package."""

    def __init__(self, text: str, file_path: str | None, code_of: Callable[[str], str]) -> None:
        """``code_of`` blanks the comments and strings of a source."""
        self._text = text
        self._path = None if file_path is None else Path(file_path)
        self._code_of = code_of
        self._declared: dict[tuple[str, str | None], list[bool]] | None = None
        self._code: str | None = None
        self._imported: set[str] = set()

    def returns_no_error(self, call: str, at: int) -> bool:
        """Whether ``call`` (``f``, ``pkg.F``, ``x.F``) at offset ``at`` has a last result that
        is no error."""
        parts = [part.strip() for part in call.split(".")]
        if ".".join(parts) in _NO_ERROR_LAST:
            return True
        if self._declared is None:
            self._declared = self._read()
        receiver: str | None = None
        if len(parts) > 1:
            if len(parts) > 2 or parts[0] in self._imported:
                return False
            receiver = _receiver_type(parts[0], self._function_before(at))
            if receiver is None:
                return False
        results = self._declared.get((parts[-1], receiver), [])
        return bool(results) and not any(results)

    def _function_before(self, at: int) -> str:
        """The text of the function around offset ``at``, up to there; empty outside one."""
        if self._code is None:
            self._code = self._code_of(self._text)
        starts = [found.start() for found in _FUNC.finditer(self._code, 0, at)]
        return self._code[starts[-1] : at] if starts else ""

    def _read(self) -> dict[tuple[str, str | None], list[bool]]:
        declared: defaultdict[tuple[str, str | None], list[bool]] = defaultdict(list)
        try:
            sources = [self._text, *self._sources_on_disk()]
        except (OSError, ValueError) as exc:
            log_and_continue(
                logger,
                exc,
                reason="a package that is not read in full may declare the function with an "
                "error, so only the written text is not enough and nothing counts as known",
                level=logging.DEBUG,
            )
            return {}
        for source in sources:
            self._imported |= imported_names(source)
            for key, results in last_results(self._code_of(source)).items():
                declared[key].extend(results)
        return dict(declared)

    def _sources_on_disk(self) -> Iterator[str]:
        """The package's other files, and the written file itself when the text is a part of it."""
        if self._path is None or not self._path.parent.is_dir():
            return
        is_whole_file = _PACKAGE_CLAUSE.search(self._text) is not None
        left = MAX_PACKAGE_BYTES
        for file in sorted(self._path.parent.glob("*.go")):
            if is_whole_file and file.name == self._path.name:
                continue
            left -= file.stat().st_size
            if left < 0:
                raise ValueError(f"the package holds more than {MAX_PACKAGE_BYTES} bytes")
            yield file.read_text(encoding="utf-8")


def imported_names(source: str) -> set[str]:
    """The names a call into an imported package may start with."""
    names: set[str] = set()
    for clause in _IMPORTS.finditer(source):
        for found in _IMPORT.finditer(clause.group("block") or clause.group("single") or ""):
            if found.group("alias"):
                names.add(found.group("alias"))
                continue
            *before, last = found.group("path").split("/")
            names.add(last)
            if before and _MAJOR_VERSION.fullmatch(last):
                names.add(before[-1])
    return names


def last_results(code: str) -> dict[tuple[str, str | None], list[bool]]:
    """``(name, receiver type or None)`` to whether the last result may be an error, for each.

    ``code`` has its comments and strings blanked. A function with fewer than two results is
    said to return an error, since nothing is known of a call that takes two from it.
    """
    declared: defaultdict[tuple[str, str | None], list[bool]] = defaultdict(list)
    for found in _FUNC.finditer(code):
        index = found.end()
        receiver: str | None = None
        if code.startswith("(", index):
            shown = _RECEIVER.match(code, index)
            if shown is None:
                continue
            receiver = shown.group(1)
            index = shown.end()
        name = _NAME.match(code, index)
        if name is None:
            continue
        index = name.end()
        if code.startswith("[", index):
            index = _past_group(code, index)
        if not code.startswith("(", index):
            continue
        index = _past_group(code, index)
        if index == len(code):
            continue
        while code[index : index + 1] in (" ", "\t"):
            index += 1
        end = _past_group(code, index) if code.startswith("(", index) else index
        results = _split(code[index + 1 : end - 1])
        declared[(name.group(1), receiver)].append(
            len(results) < 2 or _ERROR_TYPE.search(results[-1]) is not None
        )
    return dict(declared)


def _past_group(code: str, index: int) -> int:
    """The offset past the bracket that closes the one at ``index``, or the end of ``code``."""
    depth = 0
    for at in range(index, len(code)):
        if code[at] in _OPENERS:
            depth += 1
        elif code[at] in _CLOSERS:
            depth -= 1
            if depth == 0:
                return at + 1
    return len(code)


def _split(results: str) -> list[str]:
    """``results`` at its commas that stand in no bracket."""
    parts = [""]
    depth = 0
    for char in results:
        depth += (char in _OPENERS) - (char in _CLOSERS)
        if char == "," and depth == 0:
            parts.append("")
        else:
            parts[-1] += char
    return [part for part in parts if part.strip()]
