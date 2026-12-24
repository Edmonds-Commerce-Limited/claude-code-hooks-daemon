"""The variable that holds only what some tool prints, which no reader of the text can know.

GitHub #965: ``d=$(go list -m -f '{{.Dir}}' example.org/mod); grep -rn Word "$d"`` reads a tree
nobody can name from the text, so a guard warns about it. A list of what else could give the
variable a value is never complete, so the whole command has to have one form instead: ``set``
options, one assignment from a call in :data:`_CALLS`, then only commands that read or print,
with the variable alone in double quotes. The same may stand as the program of ``bash -c '...'``.
Any other command has no such variable.

The calls print a folder of a tool, a library or a new empty one. Known limit: ``go list -m``
prints a folder of the project for the project's own module and for one that ``go.mod``
replaces with a local folder.
"""

from __future__ import annotations

import re
from typing import Final

#: Bash sets no variable of its own in lower-case letters that a listed command could change.
_NAME: Final = r"[a-z][a-z0-9_]*+"
_CALLS: Final = "|".join(
    (
        r"brew[ \t]+--(?:cache|cellar|prefix)(?:[ \t]+[\w@.+-]++)?",
        r"gem[ \t]+env[ \t]+gemdir",
        r"go[ \t]+env[ \t]+(?:GOCACHE|GOMODCACHE|GOPATH|GOROOT)",
        r"go[ \t]+list[ \t]+-m[ \t]+(?:-f[ \t]+(?:'\{\{\.Dir\}\}'|\"\{\{\.Dir\}\}\")[ \t]+)?"
        r"[\w-]++(?:\.[\w-]++)+/[\w./@-]++",
        r"mktemp[ \t]+(?:-d|--directory)",
        r"npm[ \t]+root[ \t]+(?:-g|--global)",
        r"pip3?[ \t]+cache[ \t]+dir",
        r"pnpm[ \t]+(?:root[ \t]+(?:-g|--global)|store[ \t]+path)",
        r"rustc[ \t]+--print[ \t]+sysroot",
        r"yarn[ \t]+(?:cache|global)[ \t]+dir",
    )
)
_QUIET: Final = r"(?:[ \t]+2>[ \t]*+/dev/null)?"
_NEXT: Final = r"[ \t]*+(?:;|&&|\|\|?|\n)\s*+"
_PATH_BELOW: Final = r"(?:/[A-Za-z0-9_.-]++)*+"
#: A word that is no use of a variable: quoted text without an expansion, and plain characters.
_WORD: Final = (
    r"(?:'[^'\n]*+'|\"(?:[^\"$`\\\n]|\\[^\n])*+\"|\\[^\n]|[^\s;&|<>()$`\"'\\#]|(?<=[^\s])#)++"
)
#: The variable has to be a whole word: with text beside its quotes it names another place.
_USE: Final = rf"\"\$(?:(?P=name)|\{{(?P=name)\}}){_PATH_BELOW}\"(?=[\s;&|]|\Z)"
_REDIRECTION: Final = rf"(?:2>&1|[12]?>{{1,2}}[ \t]*+{_WORD})"
_READS: Final = (
    rf"(?:cat|diff|du|echo|[ef]?grep|head|ls|rg|sort|tail|wc)"
    rf"(?:[ \t]++(?:{_USE}|{_REDIRECTION}|{_WORD}))*+"
)
#: These read the project and never get the variable: an empty one would mean the project itself.
_OTHERS: Final = (
    rf"(?:git[ \t]++(?:diff|log|show|status)|true)(?:[ \t]++(?:{_REDIRECTION}|{_WORD}))*+"
)
_PROGRAM: Final = re.compile(
    rf"\s*+(?:set[ \t]+-[a-z]++(?:[ \t]+pipefail)?{_NEXT})?"
    rf"(?P<name>{_NAME})=(?P<quote>\"?)\$\([ \t]*+(?:{_CALLS}){_QUIET}[ \t]*+\)(?P=quote)"
    rf"(?:{_NEXT}(?:{_READS}|{_OTHERS}))++\s*+;?\s*+"
)
_NESTED: Final = re.compile(r"\s*+(?:bash|sh)[ \t]+-c[ \t]+'([^']*+)'\s*+")
_ROOT: Final = re.compile(rf"\$(?:\{{({_NAME})\}}|({_NAME})){_PATH_BELOW}")
#: A path below the variable that names no folder below it.
_NOT_BELOW: Final = frozenset({".", ".."})


def unknown_output_names(command: str) -> frozenset[str]:
    """The variable of ``command`` that holds only the output of a call in ``_CALLS``, if any."""
    nested = _NESTED.fullmatch(command)
    program = _PROGRAM.fullmatch(nested.group(1) if nested is not None else command)
    return frozenset() if program is None else frozenset({program.group("name")})


def is_unknown_output(root: str, names: frozenset[str]) -> bool:
    """Whether ``root`` is one of ``names``, or a plain path below it."""
    found = _ROOT.fullmatch(root)
    if found is None or not _NOT_BELOW.isdisjoint(root.split("/")):
        return False
    return (found.group(1) or found.group(2)) in names


def root_without_output(root: str) -> str | None:
    """Where ``root``, such a root, leads when the call prints nothing: ``$d/x`` is then ``/x``."""
    _, slash, below = root.partition("/")
    return slash + below if slash else None
