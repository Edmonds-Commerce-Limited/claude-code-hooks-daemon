"""The file patterns a program in a command hands to its own language's glob (GitHub #1160).

No shell expands ``glob.glob('dem*')``, but Python does, so the pattern reaches the files that
``cat dem*`` reaches. Only what an interpreter is given as a program is searched
(:func:`~claude_code_hooks_daemon.utils.program_texts.program_texts`), by spelling, for every
language with a call of that name; escaped quotes are read as quotes.

A pattern of stars alone (``glob('*')``, ``Path('lib').rglob('*')``) lists a folder, as
``os.listdir`` and ``find`` do, and spells no name: it is left out. So is a pattern the program
computes.
"""

import re
from typing import Final

from claude_code_hooks_daemon.utils.program_texts import program_texts

_INTERPRETER: Final = re.compile(r"\b(?:python|ruby|node|deno|bun|perl|php)")
_CALL_NAME: Final = "lob"
_RUBY_INDEX: Final = "Dir["
_ESCAPED_QUOTE: Final = re.compile(r"\\(?=['\"])")
#: ``Path('lib').`` before the name, the name, and the quoted text that is its first argument.
_CALL: Final = re.compile(
    r"""(?:\bPath\([ ]{0,4}(?P<fold>['"])(?P<folder>[^'"\n]{0,400})(?P=fold)[ ]{0,4}\)\.)?"""
    r"""(?:\b(?P<name>r?glob|iglob|globSync)[ ]{0,4}\(?|\bDir\[)"""
    r"""[ \t\n]{0,40}[rRbBuU]{0,2}(?P<quote>['"])(?P<pattern>[^'"\n]{0,400})(?P=quote)"""
)
_EVERY_FOLDER_CALL: Final = "rglob"
_EVERY_FOLDER: Final = "**/"
_GLOB_CHARACTERS: Final = frozenset("*?[")
_SPELLS_NOTHING: Final = "*?."


def program_glob_patterns(command: str) -> list[str]:
    """Each pattern that spells part of a file name, with the folder it is read from."""
    if (_CALL_NAME not in command and _RUBY_INDEX not in command) or not _INTERPRETER.search(
        command
    ):
        return []
    found: dict[str, None] = {}
    programs = "\n;\n".join(program_texts(command))
    for call in _CALL.finditer(_ESCAPED_QUOTE.sub("", programs)):
        pattern = call["pattern"]
        if call["name"] == _EVERY_FOLDER_CALL:
            pattern = _EVERY_FOLDER + pattern
        if not pattern.rpartition("/")[2].strip(_SPELLS_NOTHING):
            continue
        if _GLOB_CHARACTERS.isdisjoint(pattern):
            continue
        folder = f"{call['folder'].rstrip('/')}/" if call["folder"] else ""
        # Two stars stand for no folder or for some; a shell word spells one of them.
        for spelled in (pattern.replace(_EVERY_FOLDER, ""), pattern.replace(_EVERY_FOLDER, "*/")):
            found[folder + spelled] = None
    return list(found)
