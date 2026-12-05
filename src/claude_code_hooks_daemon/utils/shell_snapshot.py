"""Which glob options the Bash tool's shell runs with, read from its snapshots (#142).

Claude Code starts the Bash tool's shell from a snapshot of the user's profile
(``<config dir>/shell-snapshots/snapshot-bash-*.sh``), and that snapshot records
the user's ``shopt`` state. A bare ``**`` only recurses, and only reaches hidden
names, when ``globstar`` and ``dotglob`` are on; with both off (bash's default)
it expands like ``*``.

The hook payload names no snapshot and nothing inside one names a session, so
the running shell's own snapshot cannot be picked out. The verdict is therefore
the narrow one the owner ruled: bash's default expansion is assumed only when
EVERY readable snapshot records both options, and ``nocaseglob`` (Ledger 00474
N716), as off, and ``globasciiranges`` (N719) as on. Any snapshot that turns
either on, that cannot be read, that does not record both, or no snapshot at
all, leaves :func:`default_glob_semantics` on the conservative reading. So does
a command that runs ``shopt`` or ``set -O`` itself, since it may switch the
options on for its own run.

:func:`dot_names_hidden` answers the narrower ``dotglob`` question and differs
on one point: with no snapshot directory at all it answers bash's own default
(dot names hidden). That is the host Claude Code has never started a shell on
(CI, a fresh machine), where nothing is evidence of ``dotglob``; reading it wide
denied a bare ``*`` beside a dot entry that bash would never match. Once any
snapshot exists it must positively show bash with ``dotglob`` off.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.utils.bounded_fifo_map import BoundedFifoMap
from claude_code_hooks_daemon.utils.claude_config import claude_config_dir
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

#: The config directory's subdirectory holding the snapshots.
SNAPSHOT_DIRNAME: Final[str] = "shell-snapshots"

#: At most this many snapshots are read, newest first. The directory accumulates
#: one file per shell start; beyond the cap the older ones are not read, so a
#: stale file from long ago cannot pin the verdict and the cost stays bounded.
MAX_SNAPSHOTS_READ: int = 200

_GLOB_OPTIONS: Final[tuple[str, ...]] = ("globstar", "dotglob", "nocaseglob")
#: Options bash's default reading needs ON: certain mode reads a bracket range in
#: ASCII order, which only ``globasciiranges`` guarantees (Ledger 00474 N719).
_GLOB_OPTIONS_ON: Final[tuple[str, ...]] = ("globasciiranges",)
_SHOPT_LINE: Final[re.Pattern[str]] = re.compile(
    r"^[ \t]*shopt[ \t]+-(?P<state>[su])[ \t]+"
    r"(?P<option>globstar|dotglob|nocaseglob|globasciiranges)[ \t]*$",
    re.MULTILINE,
)
#: A command that can change the options for its own run: ``shopt ...``, ``set -O ...``,
#: ``bash -O ...`` (also inside a shell's flag cluster, ``bash -xO``/``-Ox``: Ledger
#: 00474 N720; another program's cluster, ``ls -lO``, switches nothing);
#: ``GLOBIGNORE`` (dot names match) or ``BASHOPTS`` (any option) set
#: without ``shopt``; or code the guard does not read run first (``BASH_ENV``, ``source``,
#: ``.``, ``eval``), which may run ``shopt`` itself (Ledger 00474 N716).
_SWITCHES_OPTIONS: Final[re.Pattern[str]] = re.compile(
    r"\bshopt\b|(?<!\S)[-+]O\b"
    r"|\b(?:ba|da|k|z)?sh\b[^;&|\n]*?(?<!\S)[-+][A-Za-z]*O[A-Za-z]*\b"
    r"|\b(?:GLOBIGNORE|BASHOPTS|BASH_ENV)\b|\b(?:source|eval)\b"
    r"|(?:^|[;&|({]|\b(?:then|do|else)\b)[ \t]*\.[ \t]",
    re.MULTILINE,
)

#: A glob option's name anywhere in the text, quoted, in an array or a variable
#: (``o='-O dotglob'; bash $o``), where :data:`_SWITCHES_OPTIONS` sees no ``-O``.
_NAMES_GLOB_OPTION: Final[re.Pattern[str]] = re.compile(
    r"dotglob|globstar|nocaseglob|extglob|globskipdots|GLOBIGNORE|BASHOPTS|shopt|set\s+[-+]f"
    r"|setopt|unsetopt|(?i:glob_?dots)|\(D\)"
)
#: A zsh option a snapshot may hold that lets a wildcard match dot names.
_ZSH_GLOB_OPTION: Final[re.Pattern[str]] = re.compile(r"setopt|(?i:glob_?dots)")
#: ``shopt -s`` with ``dotglob`` among several names, which :data:`_SHOPT_LINE` does not read.
_SETS_DOTGLOB_AMONG_OTHERS: Final[re.Pattern[str]] = re.compile(
    r"^[ \t]*shopt[ \t]+-s\b[^\n]*\bdotglob\b", re.MULTILINE
)

_Signature = tuple[int, tuple[tuple[str, int], ...]]

_lock = threading.Lock()
#: Verdicts kept, one per snapshot directory. Capped because the directory comes
#: from the caller; an evicted one is simply read again.
SNAPSHOT_CACHE_MAX_ENTRIES: Final[int] = 64
_cache: BoundedFifoMap[str, tuple[_Signature, bool]] = BoundedFifoMap(
    max_entries=SNAPSHOT_CACHE_MAX_ENTRIES
)


def reset_snapshot_cache() -> None:
    """Forget every cached verdict (tests, and a daemon restart)."""
    with _lock:
        _cache.clear()


def default_glob_semantics(command: str, *, config_dir: Path | None = None) -> bool:
    """Does ``command`` glob by bash's defaults: ``**`` like ``*``, no dot names, case exact?

    ``config_dir`` defaults to Claude Code's own (:func:`claude_config_dir`).
    ``False`` is the conservative answer and is returned whenever the question
    cannot be answered with certainty.
    """
    if _SWITCHES_OPTIONS.search(command):
        return False
    directory = (config_dir if config_dir is not None else claude_config_dir()) / SNAPSHOT_DIRNAME
    return _snapshots_all_off(directory)


def dot_names_hidden(command: str, *, config_dir: Path | None = None) -> bool:
    """Does a wildcard in ``command`` skip dot names, as bash does with ``dotglob`` off?

    Narrower than :func:`default_glob_semantics`, which needs every option
    proven: here only ``dotglob`` matters, and only a command that may switch
    options itself (or names a glob option anywhere: :data:`_NAMES_GLOB_OPTION`),
    or a snapshot that turns ``dotglob`` on or cannot be read, says dot names
    may match. With no snapshot at all bash's own default holds.
    """
    if _SWITCHES_OPTIONS.search(command) or _NAMES_GLOB_OPTION.search(command):
        return False
    directory = (config_dir if config_dir is not None else claude_config_dir()) / SNAPSHOT_DIRNAME
    try:
        signature, newest = _signature(directory)
    except FileNotFoundError as error:
        log_and_continue(
            logger,
            error,
            reason=f"no shell snapshots in {directory}: bash's default dotglob (off) applies",
            level=logging.DEBUG,
        )
        return True
    except OSError as error:
        log_and_continue(
            logger,
            error,
            reason=f"shell snapshots unreadable in {directory}: dot names may match",
            level=logging.DEBUG,
        )
        return False
    key = f"dotglob:{directory}"
    with _lock:
        cached = _cache.get(key)
    if cached is not None and cached[0] == signature:
        return cached[1]
    verdict = all(_shows_bash_dotglob_off(directory / name) for name in newest)
    with _lock:
        _cache[key] = (signature, verdict)
    return verdict


def _shows_bash_dotglob_off(path: Path) -> bool:
    """Does the snapshot positively show bash with ``dotglob`` off?

    Only a bash snapshot holding ``shopt -u dotglob`` and no other word about
    dot names does: a zsh snapshot, a zsh option (``setopt``, ``globdots``), a
    ``shopt -s`` naming ``dotglob`` among others, or no record of ``dotglob``
    at all, says dot names may match.
    """
    if "zsh" in path.name:
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        log_and_continue(
            logger,
            error,
            reason=f"shell snapshot {path} unreadable: dot names may match",
            level=logging.DEBUG,
        )
        return False
    if _ZSH_GLOB_OPTION.search(text) or _SETS_DOTGLOB_AMONG_OTHERS.search(text):
        return False
    states = {
        match.group("state")
        for match in _SHOPT_LINE.finditer(text)
        if match.group("option") == "dotglob"
    }
    return states == {"u"}


def _snapshots_all_off(directory: Path) -> bool:
    try:
        signature, newest = _signature(directory)
    except OSError as error:
        log_and_continue(
            logger,
            error,
            reason=f"shell snapshots unreadable in {directory}: conservative reading applies",
            level=logging.DEBUG,
        )
        return False
    key = str(directory)
    with _lock:
        cached = _cache.get(key)
    if cached is not None and cached[0] == signature:
        return cached[1]
    verdict = bool(newest) and all(_records_both_off(directory / name) for name in newest)
    with _lock:
        _cache[key] = (signature, verdict)
    return verdict


def _signature(directory: Path) -> tuple[_Signature, list[str]]:
    """The directory's mtime with the (name, mtime) of the newest snapshots, and their names."""
    directory_mtime = directory.stat().st_mtime_ns
    entries = []
    with os.scandir(directory) as scan:
        for entry in scan:
            if entry.is_file():
                entries.append((entry.stat().st_mtime_ns, entry.name))
    entries.sort(reverse=True)
    if len(entries) > MAX_SNAPSHOTS_READ:
        logger.debug(
            "%d shell snapshots in %s: reading only the newest %d",
            len(entries),
            directory,
            MAX_SNAPSHOTS_READ,
        )
        entries = entries[:MAX_SNAPSHOTS_READ]
    return (directory_mtime, tuple((name, mtime) for mtime, name in entries)), [
        name for _, name in entries
    ]


def _records_both_off(path: Path) -> bool:
    """Does the snapshot record :data:`_GLOB_OPTIONS` off and :data:`_GLOB_OPTIONS_ON` on, only?"""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        log_and_continue(
            logger,
            error,
            reason=f"shell snapshot {path} unreadable: the conservative glob reading applies",
            level=logging.DEBUG,
        )
        return False
    states: dict[str, set[str]] = {option: set() for option in (*_GLOB_OPTIONS, *_GLOB_OPTIONS_ON)}
    for match in _SHOPT_LINE.finditer(text):
        states[match.group("option")].add(match.group("state"))
    return all(states[option] == {"u"} for option in _GLOB_OPTIONS) and all(
        states[option] == {"s"} for option in _GLOB_OPTIONS_ON
    )
