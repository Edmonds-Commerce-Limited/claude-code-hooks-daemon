"""The plain values of a shell script that an Edit may move or take out (GitHub #1227).

``n=1`` matters only to the lines that name ``n``. While each of them keeps the values in front of
it, in the same branch of the same blocks, it does not matter what else such a line passes, and a
value that no line needs may go. :func:`free_lines` names the lines for which that is certain; the
caller judges every other one like a change of the folder.

Certain it is only for a name that stands in one function, or outside all of them, that the shell
itself does not use, and that no other program is given. A script that may reach a name without
writing it has no such line.

Known limit: two names that a file read into the script links with each other are taken for two.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Final, NamedTuple

from claude_code_hooks_daemon.utils.added_checks import blocks_left_open, commands_begun
from claude_code_hooks_daemon.utils.computed_names import sets_a_computed_name
from claude_code_hooks_daemon.utils.printing_functions import Line

#: The lines of a script by the function they stand in.
Scopes = Mapping[tuple[str, int], Sequence[Line]]

_COMMENT: Final = "#"
_CONTINUES: Final = "\\"
_WORD: Final = re.compile(r"\w+")
_NAME: Final = r"[A-Za-z_]\w*"
#: One value and nothing else on the line, with nothing computed or set inside it.
_VALUE: Final = (
    r"""(?:[\w./:,@%+-]|\$\w|\$\{\w+\}|'[^']*'""" r"""|"(?:[^"`\\$]|\$\w|\$\{\w+\})*")*"""
)
_PLAIN: Final = re.compile(
    rf"(?P<how>local[ \t]+|export[ \t]+)?(?P<name>{_NAME})=(?P<value>{_VALUE})"
)
_ONLY_LOCAL: Final = re.compile(rf"local(?P<names>(?:[ \t]+{_NAME})+)")
_EXPORT: Final = "export"
_LAST_WORD: Final = "$_"
#: What the shell reads by itself, and what tells the usual programs where to look.
_KNOWN_TO_THE_SHELL: Final = re.compile(
    r"_|PATH|HOME|IFS|ENV|LANG|LANGUAGE|TZ|TMPDIR|PWD|OLDPWD|REPLY|RANDOM|SECONDS|TMOUT|DIRSTACK"
    r"|SHELLOPTS|GLOBIGNORE|EXECIGNORE|FIGNORE|POSIXLY_CORRECT|FUNCNEST|TIMEFORMAT|IGNOREEOF"
    r"|\w*PATH|LC_\w+|LD_\w+|GIT_\w+|BASH\w*|HIST\w*|COMP\w*|OPT\w*|PS\d|PROMPT\w*|\w+_OPTIONS"
    r"|path|cdpath|fpath|manpath|histchars"
)
_READS_A_NAME: Final = re.compile(r"(?<![\w-])(?:eval|source|trap)(?![\w-])|(?:\A|[\s;&|({])\.\s")
_SETS_AN_OPTION: Final = re.compile(r"(?<![\w-])set\s")
_EXPORTS_ALL: Final = re.compile(r"-\w*a|allexport")
_INDIRECT: Final = "${!"
_DECLARES: Final = re.compile(r"\b(?:declare|typeset|local|export|readonly)\b")
_LINKS: Final = re.compile(r"\s-\w*[nilu]")
_GIVES_AWAY: Final = re.compile(r"\b(?:declare|typeset|export|readonly)\b")
_COMMAND: Final = re.compile(r"[^;&|]+")
_SHELL: Final = re.compile(r"(?<![\w.$-])(?:ba|da|z|k)?sh(?![\w./-])|\.(?:ba)?sh(?![\w-])")
_COMPUTED_OR_A_PATH: Final = re.compile(r"[/$`'\"\\]")
#: A program named by its path or by a value, behind a value of its own or another program.
_STARTS_BEHIND: Final = re.compile(
    r"(?<![\w$./-])(?:\w+=\S*|sudo|env|exec|command|nohup|nice|setsid|timeout|time|xargs)\s"
)
_LEAVES_A_BLOCK: Final = frozenset({"return", "break", "continue"})
_CASE: Final = ("case", "esac")
_PAIRS: Final = (("if", "fi"), ("do", "done"), _CASE)
_OTHER_BRANCH: Final = frozenset({"else", "elif"})
_NEXT_CASE: Final = ";;"


class _Mention(NamedTuple):
    """A line that names a value, and the branch it stands in."""

    text: str
    branch: int
    is_value: bool


def is_known_to_the_shell(name: str) -> bool:
    """Whether the shell itself uses the name, or it tells the usual programs where to look."""
    return _KNOWN_TO_THE_SHELL.fullmatch(name) is not None


def reaches_any_name(lines: Sequence[Line]) -> bool:
    """Whether the script may read or set a name that it does not write out."""
    return any(
        not commands.startswith(_COMMENT)
        and (
            _INDIRECT in text
            or _READS_A_NAME.search(commands) is not None
            or _exports_all(commands)
            or changes_other_names((text, commands))
        )
        for text, commands in lines
    )


def _exports_all(commands: str) -> bool:
    """Whether each value that is set behind the line goes to every program."""
    for command in _COMMAND.findall(commands):
        sets = _SETS_AN_OPTION.search(command)
        if sets is not None and _EXPORTS_ALL.search(command, sets.end()) is not None:
            return True
    return False


def free_lines(before: Scopes, edited: Scopes, matters: Callable[[Line], bool]) -> frozenset[str]:
    """The lines that only set plain values and may stand anywhere, by their text.

    ``matters`` says whether a line does more than print or check. A line that only prints a
    value reads no file by it, so its order to the value is not asked.
    """
    sides = (before, edited)
    named = [_names_of(line) for side in sides for lines in side.values() for line in lines]
    set_by: dict[str, set[str]] = {text: names for text, names in named if names}
    if not set_by:
        return frozenset()
    closed = _names_not_followed(sides)
    in_both = _count(before) & _count(edited)
    branches: dict[tuple[int, str, int], int] = {}
    old, new = (_mentions(side, set_by, matters, in_both, branches) for side in sides)
    wanted = {name for names in set_by.values() for name in names}
    changed = {
        name
        for name in wanted - closed - _needed_nowhere(set_by, wanted, old, new)
        if not _keeps_its_order(old.get(name, []), new.get(name, []))
    }
    return frozenset(text for text, names in set_by.items() if names.isdisjoint(closed | changed))


def _names_of(line: Line) -> tuple[str, set[str]]:
    """The names a line sets, makes local or uses when it does nothing else; else none."""
    text, commands = line
    value = _PLAIN.fullmatch(text)
    if value is not None and commands.startswith(text[: value.start("value")]):
        if _LAST_WORD in value["value"]:
            return text, set()
        used = set(_WORD.findall(value["value"])) if "$" in value["value"] else set()
        return text, used | {value["name"]}
    only_local = _ONLY_LOCAL.fullmatch(commands)
    return text, set() if only_local is None else set(only_local["names"].split())


def _names_not_followed(sides: Iterable[Scopes]) -> set[str]:
    """The names for which the lines of one function do not say everything."""
    closed: set[str] = set()
    for side in sides:
        stands_in: dict[str, tuple[str, int]] = {}
        times: Counter[str] = Counter()
        exported: set[str] = set()
        starts_a_script = False
        for scope, lines in side.items():
            goes_on = False
            for text, commands in lines:
                words = set(_WORD.findall(text))
                times.update(words)
                closed |= {word for word in words if stands_in.setdefault(word, scope) != scope}
                if commands.startswith(_COMMENT):
                    continue
                if goes_on:
                    # What a backslash joins to the line before is no line of its own.
                    closed |= words
                goes_on = text.endswith(_CONTINUES)
                starts_a_script = starts_a_script or _starts_a_script(commands)
                value = _PLAIN.fullmatch(text)
                if value is not None and (value["how"] or "").startswith(_EXPORT):
                    exported.add(value["name"])
                elif _GIVES_AWAY.search(commands) is not None:
                    closed |= words
        closed |= {word for word in times if is_known_to_the_shell(word)}
        closed |= {name for name in exported if times[name] > 1}
        if starts_a_script:
            # What stands in capitals may be exported by whoever starts this script.
            closed |= exported | {word for word in times if word == word.upper()}
    return closed


def _starts_a_script(commands: str) -> bool:
    if _SHELL.search(commands) is not None:
        return True
    for command in _COMMAND.findall(commands):
        behind = _STARTS_BEHIND.search(command)
        if behind and _COMPUTED_OR_A_PATH.search(command, behind.end()) is not None:
            return True
    return any(
        _COMPUTED_OR_A_PATH.search(word) is not None and "=" not in word
        for word in commands_begun(commands)
    )


def changes_other_names(line: Line) -> bool:
    """Whether a line may change a name that it does not write out, by a link or by itself."""
    text, commands = line
    return _links_names(text) or (commands != "" and sets_a_computed_name(text))


def _links_names(text: str) -> bool:
    """Whether a value set for a name may change another one, or be changed itself."""
    for command in _COMMAND.findall(text):
        declares = _DECLARES.search(command)
        if declares is not None and _LINKS.search(command, declares.end()) is not None:
            return True
    return False


def _count(side: Scopes) -> Counter[Line]:
    return Counter(line for lines in side.values() for line in lines)


def _mentions(
    side: Scopes,
    set_by: Mapping[str, set[str]],
    matters: Callable[[Line], bool],
    in_both: Counter[Line],
    branches: dict[tuple[int, str, int], int],
) -> dict[str, list[_Mention]]:
    """For each name the lines that set or need it, in their order."""
    wanted = {name for names in set_by.values() for name in names}
    found: dict[str, list[_Mention]] = {}
    for lines in side.values():
        place = _Branch(branches)
        for line in lines:
            text, commands = line
            if commands.startswith(_COMMENT):
                continue
            place.before(commands)
            is_value = text in set_by
            if is_value or matters(line):
                for name in wanted.intersection(_WORD.findall(text)):
                    found.setdefault(name, []).append(_Mention(text, place.number, is_value))
            place.behind(commands, stood=line in in_both)
    return found


class _Branch:
    """The branch a line stands in, as a number that is the same in both scripts."""

    def __init__(self, numbers: dict[tuple[int, str, int], int]) -> None:
        self._numbers = numbers
        self._open = [self._number(0, "", 0)]
        #: How often each line opened a block, or began another branch, in the open ones.
        self._times: list[Counter[str]] = [Counter()]
        self._in_case = [False]

    @property
    def number(self) -> int:
        return self._open[-1]

    def _number(self, outer: int, begun_by: str, nth: int) -> int:
        return self._numbers.setdefault((outer, begun_by, nth), len(self._numbers) + 1)

    def before(self, commands: str) -> None:
        for _ in range(-min(self._blocks_opened(commands), 0)):
            if len(self._open) > 1:
                self._open.pop()
                self._times.pop()
                self._in_case.pop()
        if next(iter(commands_begun(commands)), "") in _OTHER_BRANCH:
            self._next(commands)

    def behind(self, commands: str, *, stood: bool) -> None:
        opened = self._blocks_opened(commands)
        in_case = blocks_left_open(commands, *_CASE) > 0
        for _ in range(max(opened, 0)):
            self._times[-1][commands] += 1
            self._open.append(self._number(self.number, commands, self._times[-1][commands]))
            self._times.append(Counter())
            self._in_case.append(in_case)
        if opened >= 0 and _NEXT_CASE in commands:
            self._next(commands)
        elif stood and not _LEAVES_A_BLOCK.isdisjoint(commands_begun(commands)):
            # What stands behind such a line does not always run.
            self._next(commands)

    def _next(self, commands: str) -> None:
        self._times[-1][commands] += 1
        self._open[-1] = self._number(self.number, commands, self._times[-1][commands])

    def _blocks_opened(self, commands: str) -> int:
        round_ones = commands.count("(") - commands.count(")")
        if self._in_case[-1] or blocks_left_open(commands, *_CASE) > 0:
            # One that only closes ends the pattern of a case.
            round_ones = max(round_ones, 0)
        return (
            sum(blocks_left_open(commands, *pair) for pair in _PAIRS)
            + round_ones
            + commands.count("{")
            - commands.count("}")
        )


def _needed_nowhere(
    set_by: Mapping[str, set[str]],
    wanted: set[str],
    old: Mapping[str, Sequence[_Mention]],
    new: Mapping[str, Sequence[_Mention]],
) -> set[str]:
    """The names that no line needs in both scripts, not even by another value made of them."""
    made_of: dict[str, set[str]] = {}
    for text, names in set_by.items():
        value = _PLAIN.fullmatch(text)
        if value is not None:
            made_of.setdefault(value["name"], set()).update(names)
    needed = [name for name in wanted if _needs(old.get(name, [])) & _needs(new.get(name, []))]
    found = set(needed)
    while needed:
        more = made_of.get(needed.pop(), set()) - found
        found |= more
        needed.extend(more)
    return wanted - found


def _needs(mentions: Iterable[_Mention]) -> Counter[str]:
    return Counter(mention.text for mention in mentions if not mention.is_value)


def _keeps_its_order(old: Sequence[_Mention], new: Sequence[_Mention]) -> bool:
    """Whether each line that needs the name still has the values in front of it that it had."""
    old_values, old_needs = _by_values(old)
    new_values, new_needs = _by_values(new)
    if old_values != new_values:
        return False
    added = _needs(new) - _needs(old)
    for need, times in (new_needs - old_needs).items():
        if added[need[0]] < times:
            return False
        added[need[0]] -= times
    return True


def _by_values(
    mentions: Sequence[_Mention],
) -> tuple[list[_Mention], Counter[tuple[str, int, int]]]:
    """The values in their order, and each other line with how many of them stand before it."""
    values: list[_Mention] = []
    needs: Counter[tuple[str, int, int]] = Counter()
    for mention in mentions:
        if mention.is_value:
            values.append(mention)
        else:
            needs[mention.text, mention.branch, len(values)] += 1
    return values, needs


__all__ = [
    "Scopes",
    "changes_other_names",
    "free_lines",
    "is_known_to_the_shell",
    "reaches_any_name",
]
