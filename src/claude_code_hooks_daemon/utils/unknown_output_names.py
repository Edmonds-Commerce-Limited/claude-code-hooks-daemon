"""Which variables hold only what some command prints, which no reader of the text can know.

GitHub #965: ``d=$(go list -m -f '{{.Dir}}' example.org/mod); grep -rn Word "$d"`` reads a tree
nobody can name from the text, so a guard warns about it. The answer is closed by construction:
wherever the name stands in the command it is either used as ``$name`` or assigned from a
call in :data:`_CALLS`, which print a folder of a tool, a library or a new empty one. Every
other command may print a place the text names, or the project's own (``echo``, ``pwd``, ``npm
prefix``), and a name anything else could set is not in the answer.
"""

from __future__ import annotations

import re
from typing import Final

_NAME: Final = r"[A-Za-z_][A-Za-z0-9_]*"
#: Calls whose output the text does not show, each written out in full. ``go list -m`` without a
#: module that has a host name prints the project's own folder.
_CALLS: Final = "|".join(
    (
        r"brew\s+--(?:cache|cellar|prefix)(?:\s+[\w@.+-]+)?",
        r"gem\s+env\s+gemdir",
        r"go\s+env\s+(?:GOCACHE|GOMODCACHE|GOPATH|GOROOT)",
        r"go\s+list\s+-m\s+(?:-f\s+(?:'[^'\n]*'|\"[^\"`$\n]*\")\s+)?"
        r"[\w-]+(?:\.[\w-]+)+/[\w./@-]+",
        r"mktemp(?:\s+(?:-d|--directory))?",
        r"npm\s+root(?:\s+(?:-g|--global))?",
        r"pip3?\s+cache\s+dir",
        r"pnpm\s+(?:root(?:\s+(?:-g|--global))?|store\s+path)",
        r"rustc\s+--print\s+sysroot",
        r"yarn\s+(?:cache|global)\s+dir",
    )
)
#: ``name=$(call)`` or ``name="$(call)"``.
_ASSIGNED: Final = re.compile(
    rf"(?<![A-Za-z0-9_$-])({_NAME})=(\"?)\$\(\s*(?:{_CALLS})(?:\s+2>\s*/dev/null)?\s*\)\2(?=[\s;&|)'\"]|$)"
)
#: A name where the text does not use its value.
_BARE: Final = re.compile(rf"(?<![A-Za-z0-9_$])(?<!\$\{{)({_NAME})(?![A-Za-z0-9_])")
#: The letters of an option, which may end in a name it sets (``printf -vd``, ``read -ad``).
_OPTION: Final = re.compile(r"(?<![^\s'\"(])-([A-Za-z0-9_]+)")
_ROOT: Final = re.compile(rf"\$(?:\{{({_NAME})\}}|({_NAME}))(/[A-Za-z0-9_./-]*)?")
_PARENT: Final = ".."
#: What could make one of the calls something else: a function, an alias, another search path.
_REDEFINES: Final = re.compile(
    r"\(\s*\)|\b(?:alias|function|hash|enable|source)\b|\bPATH=|(?<!\S)\.\s"
)


def unknown_output_names(command: str) -> frozenset[str]:
    """The variables of ``command`` whose every value is the output of a call in ``_CALLS``."""
    assigned = {found.start(1): found.group(1) for found in _ASSIGNED.finditer(command)}
    names = frozenset(assigned.values())
    if not names or _REDEFINES.search(command) is not None:
        return frozenset()
    refused: set[str] = set()
    lengths = {len(name) for name in names}
    options: set[int] = set()
    for option in _OPTION.finditer(command):
        letters = option.group(1)
        options.add(option.start(1))
        refused.update(letters[-length:] for length in lengths if length < len(letters))
    refused.update(
        found.group(1)
        for found in _BARE.finditer(command)
        if found.start(1) not in assigned and found.start(1) not in options
    )
    return names - refused


def is_unknown_output(root: str, names: frozenset[str]) -> bool:
    """Whether ``root`` is one of ``names``, or a plain path below it."""
    found = _ROOT.fullmatch(root)
    if found is None or _PARENT in (found.group(3) or "").split("/"):
        return False
    return (found.group(1) or found.group(2)) in names
