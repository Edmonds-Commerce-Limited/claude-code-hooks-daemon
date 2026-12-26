"""Which folder a command is in for certain once its first ``cd`` has run (GitHub #1170).

``cd sub && wc -l *`` opens what lies in ``sub``, and nothing of the folder it started in. A
guard that judges a word from every folder a command passes through may leave the first out
here. The answer relaxes a guard, so a shape that is not known for certain has none.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.path_predicates import path_is_dir

_SIGN: Final = r"[ \t]*(?P<sign>&&|;(?!;)|\n)"
#: What a move prints, thrown away.
_SILENCED: Final = r"(?:[ \t]*>[ \t]*/dev/null)?"
#: A ``cd`` or ``pushd`` to one literal folder and the sign that ends it. After ``;`` or a line
#: break the rest also runs when it failed, so the folder must exist whichever sign it is.
_MOVE: Final = re.compile(
    r"\s*(?P<verb>cd|pushd)[ \t]+(?:'(?P<single>[\w./@%+,: -]+)'"
    r"|\"(?P<double>[\w./@%+,: -]+)\"|(?P<bare>[\w./@%+,:-]+))" + _SILENCED + _SIGN
)
_NAME: Final = r"(?:'[\w./@%+,: -]+'|\"[\w./@%+,: -]+\"|[\w./@%+,:][\w./@%+,:-]*)"
#: A ``mkdir`` of literal folders. One that is not there yet is made empty, so ``cd`` into it
#: that must succeed (``&&``) leaves the first folder just as well.
_MAKE: Final = re.compile(rf"\s*mkdir(?P<parents>[ \t]+-p)?(?P<names>(?:[ \t]+{_NAME})+)" + _SIGN)
#: A group that is the whole command, and holds no other.
_WHOLE_GROUP: Final = re.compile(r"\s*\((?P<body>[^()]*)\)\s*")
#: A move that is the last thing the command does: nothing is opened from where it leads.
_LAST_MOVE: Final = re.compile(
    rf"(?:&&|;|\n)[ \t]*(?:popd|cd(?:[ \t]+(?:-|{_NAME}))?)" + _SILENCED + r"[\s;]*\Z"
)
#: Text that runs when the shell ends, so after the last move.
_RUNS_AT_THE_END: Final = re.compile(r"\btrap\b")
_QUOTES: Final = str.maketrans("", "", "'\"\\")
#: Text with which a later command may be back in the first folder, or in one not known here.
_MAY_RETURN: Final = re.compile(
    r"OLDPWD|CDPATH|popd|~[-+0-9]|\bpushd[ \t]+\+"
    r"|\b(?:cd|pushd)\b(?![ \t]+[\w./@%+,:])"
    r"|(?:-C|--chdir)[=\s]*[$`]"
)


#: What may stand in one ``&&`` chain although it holds a ``&``.
_CHAIN_SIGNS: Final = re.compile(r"&&|\d*>&(?:\d+|-)|&>")
#: A sign behind which a command runs whatever became of the ones before it.
_LEAVES_CHAIN: Final = re.compile(r"[;&\n]|\|\|")


def _is_one_chain(text: str) -> bool:
    """Whether nothing in ``text`` runs once a command before it has failed.

    A sign inside quotes counts as one, which only withholds the answer.
    """
    return _LEAVES_CHAIN.search(_CHAIN_SIGNS.sub(" ", text.strip())) is None


def _made_folders(make: re.Match[str], base: str | None) -> set[str]:
    """The folders ``make`` names, seen from ``base``; with ``-p`` those above them too."""
    made: set[str] = set()
    for name in re.findall(_NAME, make.group("names")):
        named = name.strip("'\"")
        if base is None and not named.startswith("/"):
            continue
        folder = Path(os.path.normpath(Path(base or "/") / named))
        made.add(str(folder))
        if make.group("parents"):
            made.update(str(above) for above in folder.parents)
    return made


def _without_last_moves(text: str) -> str:
    """``text`` without the moves it ends with, unless something may run after them."""
    if _RUNS_AT_THE_END.search(text.translate(_QUOTES)) is not None:
        return text
    while (last := _LAST_MOVE.search(text)) is not None:
        text = text[: last.start()]
    return text


#: ``for d in a b; do (cd $d && wc -l *); done`` as the whole command, over written-out names.
#: The one thing that may stand beside the group is an ``echo`` of plain text.
_LOOP: Final = re.compile(
    r"\s*for[ \t]+(?P<name>[a-z_]\w*)[ \t]+in(?P<words>(?:[ \t]+[\w./@%+,:][\w./@%+,:-]*)+)"
    r"[ \t]*[;\n]\s*do\s+(?:echo[ \t][^;&|()*?\[`<>\n]*[;\n]\s*)?"
    r"\(\s*(?P<verb>cd|pushd)[ \t]+(?P<quote>\"?)\$(?:(?P=name)|\{(?P=name)\})(?P=quote)"
    r"(?P<body>[ \t]*(?:&&|;|\n)[^()]*)\)[ \t]*[;\n]\s*done\s*"
)


def _after_loop(loop: re.Match[str], cwd: str | None) -> tuple[str, str] | None:
    """The first folder of ``loop``, and its body once per folder with the move between them."""
    turns: dict[str, str] = {}
    for word in loop.group("words").split():
        reached = after_leading_moves(f"{loop.group('verb')} {word}{loop.group('body')}", cwd)
        if reached is None or "'" in reached[0]:
            return None
        turns[reached[0]] = reached[1]
    first, *others = turns
    return first, "\n".join([turns[first], *(f"cd '{each}'\n{turns[each]}" for each in others)])


#: ``D=sub;``, one written-out word, and the move to it: ``cd "$D"``.
_SET_VALUE: Final = re.compile(
    r"\s*(?P<name>[A-Za-z_]\w*)=(?P<quote>['\"]?)(?P<value>[\w./@%+,:][\w./@%+,:-]*)(?P=quote)"
    + _SIGN
)
_MOVE_TO_VALUE: Final = re.compile(
    r"\s*(?P<verb>cd|pushd)[ \t]+(?P<quote>\"?)\$(?:(?P<plain>\w+)|\{(?P<braced>\w+)\})(?P=quote)"
    r"(?=[ \t]*(?:&&|;|\n|>))"
)
#: Names whose value changes where a move leads, or how a word is split.
_NAMES_THAT_STEER: Final = frozenset({"CDPATH", "HOME", "IFS", "OLDPWD", "PWD"})


def _with_first_value_put_in(command: str) -> str:
    """``command`` from its first move on when it starts ``D=sub; cd $D``, or unchanged.

    Unchanged too when the rest names the value again: what it stands for there is not judged.
    """
    values: dict[str, str] = {}
    ahead = command
    while (found := _SET_VALUE.match(ahead)) is not None:
        values[found.group("name")] = found.group("value")
        ahead = ahead[found.end() :]
    if not values or _NAMES_THAT_STEER.intersection(values):
        return command
    move = _MOVE_TO_VALUE.match(ahead)
    if move is not None:
        name = move.group("plain") or move.group("braced")
        if name not in values:
            return command
        ahead = f"{move.group('verb')} {values[name]}{ahead[move.end() :]}"
    named_again = re.compile(rf"\b(?:{'|'.join(values)})\b")
    first = _MOVE.match(ahead)
    if first is None or named_again.search(ahead, first.end()) is not None:
        return command
    return ahead


def after_leading_moves(command: str, cwd: str | None) -> tuple[str, str] | None:
    """The folder ``command`` is in once its first moves have run, and the text that follows.

    ``None`` when it starts with no ``cd`` that is certain to succeed, or may move back.
    """
    command = _with_first_value_put_in(command)
    loop = _LOOP.fullmatch(command)
    if loop is not None:
        return _after_loop(loop, cwd)
    group = _WHOLE_GROUP.fullmatch(command)
    rest = command if group is None else group.group("body")
    folder: str | None = None
    made: set[str] = set()
    # Whether a mkdir that fails skips what follows, up to the next ``;`` or line break.
    hangs = False
    ahead = rest
    while True:
        make = _MAKE.match(ahead)
        if make is not None:
            made |= _made_folders(make, folder or cwd)
            hangs = make.group("sign") == "&&"
            ahead = ahead[make.end() :]
            continue
        move = _MOVE.match(ahead)
        if move is None:
            break
        target = move.group("single") or move.group("double") or move.group("bare")
        if move.group("verb") == "pushd" and target.startswith("+"):
            break
        if target.startswith("-") or (cwd is None and not target.startswith("/")):
            break
        reached = os.path.normpath(Path(folder or cwd or "/") / target)
        is_new = reached in made and move.group("sign") == "&&" and not os.path.lexists(reached)
        if not is_new and (
            not path_is_dir(reached, unreadable_means=False) or not os.access(reached, os.X_OK)
        ):
            break
        chained = move.group("sign") == "&&" and _is_one_chain(ahead[move.end() :])
        if (hangs or is_new) and not chained:
            break
        ahead = ahead[move.end() :]
        folder, rest = reached, ahead
    if folder is None:
        return None
    rest = _without_last_moves(rest)
    if _MAY_RETURN.search(rest.translate(_QUOTES)) is not None:
        return None
    return folder, rest
