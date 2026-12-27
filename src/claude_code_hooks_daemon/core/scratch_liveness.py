"""What the running processes use: working directories, open files, and paths they name.

A process holds a directory when it works in it, holds a file inside it open, or names it (as
whole path components) in its command line or environment. Every reading fails towards "held": a
process that may hold more than our privileges and cannot be read is reported, never skipped.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProcessCwdReading:
    """Every readable process working directory, and the pids that could not be read."""

    cwds: Mapping[int, Path]
    unreadable: tuple[int, ...]
    #: pid -> every path it holds open by a descriptor or a memory map.
    open_paths: Mapping[int, tuple[Path, ...]] = field(default_factory=dict)
    #: pid -> its command line and environment: a running job naming an entry holds it.
    texts: Mapping[int, str] = field(default_factory=dict)
    #: Unreadable processes run by other users only, skipped (:func:`_runs_as_another_user`).
    skipped_other_users: int = 0
    #: Unreadable processes of our own user holding no more than its privileges
    #: (:func:`_is_plain_own`): they are named, never read as liveness unknown.
    unreadable_own: tuple[int, ...] = ()
    #: pid -> printable command name (``/proc/<pid>/comm``): a name for each pid in ``unreadable``,
    #: ``?`` where it could not be read.
    names: Mapping[int, str] = field(default_factory=dict)
    #: The processes the reader was started from (:func:`_callers`): its shell and those above it.
    callers: frozenset[int] = frozenset()


#: Where the kernel lists processes.
PROC_ROOT = Path("/proc")


def checkout_owner_uids(*paths: Path) -> frozenset[int]:
    """The uids that own ``paths`` (the project root, its scratch directory).

    A path that cannot be stated contributes nothing: the others still name
    the owners, and with none at all the #617 skip applies as before.
    """
    owners: set[int] = set()
    for path in paths:
        try:
            owners.add(path.stat().st_uid)
        except OSError as exc:
            log_and_continue(logger, exc, reason=f"{path}: owner unreadable", level=logging.DEBUG)
    return frozenset(owners)


def read_process_cwds(
    *,
    proc_root: Path = PROC_ROOT,
    own_pid: int | None = None,
    euid: int | None = None,
    checkout_owners: frozenset[int] = frozenset(),
) -> ProcessCwdReading:
    """pid -> working directory from ``<proc_root>/<pid>/cwd``, naming each pid that failed.

    Unlike ``worktree_reaping.default_process_cwds``, a pid is skipped only when
    it has exited (its ``cwd`` link is gone) or is a known non-dumpable agent
    (``NON_DUMPABLE_AGENT_COMMS``) whose ``cwd`` the kernel hides; any other
    failure, permission included, is reported, because an unread process may
    be sitting in the entry. The link is read, not followed, so a deleted
    directory still reads.

    The one exception is a process that runs as another user only
    (:func:`_runs_as_another_user`, ``euid`` defaulting to ours): it is skipped
    and counted in ``skipped_other_users`` (issue #617). On a multi-user host an
    ordinary user can never read root's or another user's links, so counting
    them as unknown would leave every entry STUCK for ever. Removal is
    permanent, so a user who can be working in this checkout is never skipped:
    a process whose uid is in ``checkout_owners`` (the owners of the project
    root and its scratch directory, which differ across a bind mount) stays
    unknown. Our own user's unreadable processes are reported in
    ``unreadable``, and as root nothing is skipped. Among them, one whose every
    uid is ours and whose capability sets hold only harmless capabilities
    (:func:`_is_plain_own`)
    goes in ``unreadable_own`` instead: a desktop agent that made itself
    non-dumpable, which the sweep names but does not read as liveness unknown
    (GitHub #617, #732). One that may hold more than our privileges, as under
    sudo, a setuid program or a setcap tool, stays in ``unreadable``: its
    children may run as root only, where nothing else would show the entry live.

    Blind spot (#652): inside a container the host's processes are not in this
    process table at all, so one working in a bind-mounted entry is never seen
    and only the entry's expiry age protects it. A second, of the same kind: a
    setuid helper that starts a root-only child and then drops every privilege
    for good stays non-dumpable and is set apart as plain, and its child is
    skipped as another user's, so only the entry's age protects what the
    child works in.
    No ``proc_root`` at all (a non-Linux host) reads nothing; the sweep treats
    an empty map as liveness unknown.
    """
    if not proc_root.is_dir():
        return ProcessCwdReading({}, ())
    me = os.getpid() if own_pid is None else own_pid
    reader = os.geteuid() if euid is None else euid
    skipped = 0
    cwds: dict[int, Path] = {}
    open_paths: dict[int, tuple[Path, ...]] = {}
    texts: dict[int, str] = {}
    unreadable: list[int] = []
    unreadable_own: list[int] = []
    names: dict[int, str] = {}
    for entry in sorted(proc_root.iterdir()):
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        pid = int(entry.name)
        try:
            cwds[pid] = (entry / "cwd").readlink().resolve()
            open_paths[pid] = (*_descriptor_paths(entry), *_mapped_paths(entry))
            texts[pid] = _process_text(entry)
        except (FileNotFoundError, ProcessLookupError) as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"process {pid} exited between listing and reading, so it is in no entry",
                level=logging.DEBUG,
            )
            continue
        except OSError as exc:
            if _is_non_dumpable_agent(entry):
                log_and_continue(
                    logger,
                    exc,
                    reason=f"process {pid} is a non-dumpable agent whose cwd the kernel hides",
                    level=logging.DEBUG,
                )
                continue
            if _runs_as_another_user(entry, reader, checkout_owners):
                log_and_continue(
                    logger,
                    exc,
                    reason=f"process {pid} runs as another user only: skipped",
                    level=logging.DEBUG,
                )
                skipped += 1
                continue
            if _is_plain_own(entry, reader):
                unreadable_own.append(pid)
                continue
            unreadable.append(pid)
            names[pid] = _process_comm(entry)
    return ProcessCwdReading(
        cwds,
        tuple(sorted(unreadable)),
        open_paths,
        texts,
        skipped,
        tuple(sorted(unreadable_own)),
        names,
        _callers(proc_root, me),
    )


#: The ``/proc/<pid>/status`` line naming the parent process.
_PARENT_LINE = "PPid:"


def _callers(proc_root: Path, pid: int) -> frozenset[int]:
    """The parent of ``pid`` and every process above it; those found when one cannot be read."""
    found: set[int] = set()
    current = pid
    while True:
        try:
            text = (proc_root / str(current) / "status").read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError as exc:
            log_and_continue(
                logger, exc, reason=f"the parent of {current} is not known", level=logging.DEBUG
            )
            break
        named = [line for line in text.splitlines() if line.startswith(_PARENT_LINE)]
        value = named[0].removeprefix(_PARENT_LINE).strip() if named else ""
        parent = int(value) if value.isdigit() else 0
        if parent == 0 or parent == pid or parent in found:
            break
        found.add(parent)
        current = parent
    return frozenset(found)


_UNNAMED = "?"


def _process_comm(proc_entry: Path) -> str:
    """The command name in ``<proc_entry>/comm`` (world-readable), safe to print.

    A process sets its own comm, any byte but NUL, so every character that is
    not printable (a newline, a tab, an escape) becomes ``?``: the name goes
    into report lines and must not forge one. Empty or unreadable: ``?``.
    """
    try:
        raw = (proc_entry / "comm").read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"{proc_entry}/comm unreadable: the process is named '{_UNNAMED}'",
            level=logging.DEBUG,
        )
        return _UNNAMED
    name = "".join(char if char.isprintable() else _UNNAMED for char in raw.rstrip("\n"))
    return name or _UNNAMED


#: The ``/proc/<pid>/status`` line naming the real, effective, saved and filesystem uids.
_UID_LINE = "Uid:"

#: The superuser: it can read every process, so it never skips one.
_ROOT_UID = 0


def _runs_as_another_user(
    proc_entry: Path, reader: int, checkout_owners: frozenset[int] = frozenset()
) -> bool:
    """True when none of the process's uids is ``reader`` or a checkout owner, and ``reader`` is not root.

    ``status`` is world-readable even when ``cwd`` is not; the owner of
    ``/proc/<pid>`` itself is not used, because a non-dumpable process of ours
    shows as root's. A status that cannot be read or holds no uid line proves
    nothing: False, so the process stays unknown.
    """
    if reader == _ROOT_UID:
        return False
    try:
        text = (proc_entry / "status").read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"{proc_entry}/status unreadable: its owner is unknown, so it stays unknown",
            level=logging.DEBUG,
        )
        return False
    for line in text.splitlines():
        if line.startswith(_UID_LINE):
            fields = line[len(_UID_LINE) :].split()
            if not fields or not all(value.isdigit() for value in fields):
                return False
            return not ({int(value) for value in fields} & {reader, *checkout_owners})
    return False


#: The ``/proc/<pid>/status`` lines naming the capability sets, in hex, a
#: process uses, can make effective at will, or can pass to a child through a
#: binary's file-inheritable set (a child's permitted set after execve is
#: (P.inh & F.inh) | F.perm | P.amb): permitted, effective, ambient, inheritable.
#: The bounding set only limits, so it is not read.
_CAP_LINES = ("CapPrm:", "CapEff:", "CapAmb:", "CapInh:")

#: The capabilities a process may hold and still be "plain own": a bitmask.
#: A capability may be added only if it grants no uid/gid change (CAP_SETUID 7,
#: CAP_SETGID 6), no DAC or ownership override (CAP_DAC_OVERRIDE 1,
#: CAP_DAC_READ_SEARCH 2, CAP_FOWNER 3, CAP_CHOWN 0), no ptrace (CAP_SYS_PTRACE
#: 19), no namespace or mount power (CAP_SYS_ADMIN 21), and no capability
#: setting (CAP_SETPCAP 8, CAP_SETFCAP 31); see capabilities(7).
#: CAP_WAKE_ALARM (35) only arms CLOCK_REALTIME_ALARM/CLOCK_BOOTTIME_ALARM timers.
_HARMLESS_CAPABILITIES = 1 << 35


def _is_plain_own(proc_entry: Path, reader: int) -> bool:
    """True when every uid of the process is ``reader`` and its capabilities are all harmless.

    Each of the permitted, effective, ambient and inheritable sets must lie
    within ``_HARMLESS_CAPABILITIES``, so the process holds no privilege beyond
    ours now and cannot raise one or hand one to a child: it cannot start a
    child that runs as root only. A permitted or ambient capability counts as
    well as an effective one, because the process can make it effective at
    will. A status that cannot be read, or that lacks a line, proves nothing:
    False, so the process stays unknown.
    """
    try:
        text = (proc_entry / "status").read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"{proc_entry}/status unreadable: its privileges are unknown",
            level=logging.DEBUG,
        )
        return False
    uids: list[str] | None = None
    caps: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith(_UID_LINE):
            uids = line[len(_UID_LINE) :].split()
        for label in _CAP_LINES:
            if line.startswith(label):
                caps[label] = line[len(label) :].strip()
    if not uids or uids != [str(reader)] * len(uids):
        return False
    if any(not caps.get(label) for label in _CAP_LINES):
        return False
    try:
        return all(int(caps[label], 16) & ~_HARMLESS_CAPABILITIES == 0 for label in _CAP_LINES)
    except ValueError as exc:
        log_and_continue(
            logger, exc, reason=f"{proc_entry}: capability set unparsed", level=logging.DEBUG
        )
        return False


#: The ``/proc/<pid>`` files whose text may name a path a running job works in.
_PROCESS_TEXT_FILES = ("cmdline", "environ")

#: Between the command line and the environment in a process's text. It holds a
#: NUL, which the text never otherwise does (:func:`_process_text` makes every
#: NUL a space), so no command line can forge it.
ENVIRON_SEPARATOR = "\n\0\n"


def _process_text(entry: Path) -> str:
    """The process's command line and environment, NUL separators made spaces.

    A file that is gone means the process exited: it contributes nothing. Any
    other failure is raised, so the process is reported unreadable (liveness
    unknown), never treated as naming nothing.
    """
    parts: list[str] = []
    for name in _PROCESS_TEXT_FILES:
        try:
            raw = (entry / name).read_bytes()
        except FileNotFoundError as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"{entry}/{name} is gone: the process exited",
                level=logging.DEBUG,
            )
            continue
        parts.append(raw.replace(b"\0", b" ").decode("utf-8", errors="replace"))
    return ENVIRON_SEPARATOR.join(parts)


#: Processes that mark themselves non-dumpable, so without CAP_SYS_PTRACE the
#: kernel refuses even root their ``cwd``, ``fd`` and ``maps``. They are
#: key-holding daemons that never work inside a scratch entry; one of them
#: must not leave every sweep and worktree evacuation "incomplete" for ever.
NON_DUMPABLE_AGENT_COMMS = frozenset({"ssh-agent", "gpg-agent"})


def _is_non_dumpable_agent(proc_entry: Path) -> bool:
    """True when ``<proc>/<pid>/comm`` (world-readable) names a known non-dumpable agent."""
    try:
        comm = (proc_entry / "comm").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return False
    return comm in NON_DUMPABLE_AGENT_COMMS


#: What the kernel appends to a descriptor link whose file has been unlinked.
_DELETED_SUFFIX = " (deleted)"

#: A ``maps`` line's path is its sixth field onward; earlier fields hold no space.
_MAPS_FIELDS_BEFORE_PATH = 5


def _file_path(text: str) -> Path | None:
    """The file a descriptor link or map names, or None for a socket, pipe or anonymous map."""
    if not text.startswith("/"):
        return None
    return Path(text.removesuffix(_DELETED_SUFFIX))


def _descriptor_paths(entry: Path) -> tuple[Path, ...]:
    """Every file ``<entry>/fd`` holds open.

    A table that is gone means the process exited and holds nothing; a
    descriptor closed while the table is read holds nothing either. Any other
    failure is raised: an unread table may hold a file inside an entry.
    """
    try:
        links = list((entry / "fd").iterdir())
    except FileNotFoundError as exc:
        log_and_continue(
            logger, exc, reason="a process with no fd table has exited", level=logging.DEBUG
        )
        return ()
    found: list[Path] = []
    for link in links:
        try:
            target = str(link.readlink())
        except FileNotFoundError as exc:
            log_and_continue(
                logger,
                exc,
                reason="a descriptor closed while listed holds nothing",
                level=logging.DEBUG,
            )
            continue
        path = _file_path(target)
        if path is not None:
            found.append(path)
    return tuple(found)


def _mapped_paths(entry: Path) -> tuple[Path, ...]:
    """Every file ``<entry>/maps`` maps; a missing map means the process exited."""
    try:
        text = (entry / "maps").read_text(encoding="utf-8", errors="surrogateescape")
    except FileNotFoundError as exc:
        log_and_continue(
            logger, exc, reason="a process with no memory map has exited", level=logging.DEBUG
        )
        return ()
    found: list[Path] = []
    for line in text.splitlines():
        fields = line.split(maxsplit=_MAPS_FIELDS_BEFORE_PATH)
        if len(fields) > _MAPS_FIELDS_BEFORE_PATH:
            path = _file_path(fields[_MAPS_FIELDS_BEFORE_PATH])
            if path is not None:
                found.append(path)
    return tuple(found)


#: The keys the background tracker records a process and its time under.
PID_KEY = "pid"
PID_START_KEY = "pid_start"
RECORDED_AT_KEY = "recorded_at"

#: ``/proc/<pid>/stat``: the process start time (clock ticks after boot) is field 22,
#: the 20th after the parenthesised command name, which may itself hold spaces.
_STAT_START_INDEX = 19


def process_start_ticks(pid: int, *, proc_root: Path = PROC_ROOT) -> int:
    """The start time of process ``pid`` in clock ticks after boot.

    Raises ``FileNotFoundError``/``ProcessLookupError`` when the process is
    gone, any other ``OSError`` when it cannot be read, and ``ValueError`` when
    its ``stat`` line has no start time.
    """
    text = (proc_root / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    fields = text.rpartition(")")[2].split()
    if len(fields) <= _STAT_START_INDEX:
        raise ValueError(f"process {pid} stat has no start time")
    return int(fields[_STAT_START_INDEX])


#: Characters that continue a file name: after the needle, only these make it another
#: entry (``rv-p625b``, ``rv-p625.bak``). Anything else ends the path (Plan 00646).
_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")


#: Text in a shell word that makes the directory before a relative needle unknowable.
_DYNAMIC_PREFIX = re.compile(r"""[$`({~'"*?\[\\]""")

#: What ends a literal path inside one shell word (``VAR=/p``, ``PATH=/a:/b``).
_WORD_PATH_BREAKS = re.compile(r"[=:,;<>|&]")


def checkout_root(entry: str, relative: str | None) -> str | None:
    """The project root ``entry`` sits in, from its path and its project-relative path.

    ``None`` when ``relative`` is empty or is not the tail of ``entry``: the root
    is then unknown, and :func:`command_names_path` proves nothing about where a
    path points.
    """
    if relative and entry.endswith(f"/{relative}"):
        return entry[: -len(relative) - 1] or "/"
    return None


def _points_elsewhere(before: str, root: str | None) -> bool:
    """Whether ``before``, the text ahead of a relative needle, PROVES it names another directory.

    Only a literal absolute path does, and only when it is not this checkout:
    the last shell word (whole, not split on quotes or brackets) starts with
    ``/`` (after any opening quote and a ``VAR=`` or ``:`` list separator),
    holds no ``$``, backtick, ``(``, ``{``, ``~`` or quote, and its real path
    differs from the real path of ``root``. A relative or dynamic prefix, or an
    unknown ``root``, proves nothing, so the needle is still held.
    """
    if root is None:
        return False
    words = before.split()
    word = words[-1].lstrip("'\"") if words and not before[-1:].isspace() else ""
    if _DYNAMIC_PREFIX.search(word):
        return False
    segment = _WORD_PATH_BREAKS.split(word)[-1]
    if not segment.startswith("/"):
        return False
    return os.path.realpath(segment.rstrip("/") or "/") != os.path.realpath(root)


#: A first statement ``cd <path> &&``: the path and what follows. Only ``&&``: after
#: ``;`` a failed ``cd`` leaves the rest running in the original directory.
_LEADING_CD = re.compile(r"\s*cd\s+([^\s;&|]+)\s*&&(.*)", re.DOTALL)

#: Anything that can move the base directory of a later relative path: a directory
#: change (any case), or a tool flag that re-roots its own paths. Deliberately broad.
_BASE_CHANGE = re.compile(
    r"\b(?:cd|pushd|popd|chdir)\b"
    r"|(?<!\S)-(?-i:C)"
    r"|--(?:directory|prefix|rootdir|work-tree|git-dir|cwd|working-directory|project-directory)\b",
    re.IGNORECASE,
)

#: The start of the line Claude Code wraps around every Bash command: ``bash -c`` sourcing
#: a shell snapshot. What follows it is Claude Code's own prelude, which changes with
#: every release, so it is recognised by where it sits, never by its text.
_WRAPPER_START = re.compile(
    r"^\S*bash -c source [\w./-]*/\.claude/shell-snapshots/snapshot-[\w.-]*\.sh(?=\s)"
)
#: The end of that line: ``eval '<literal>'`` (``'\''`` or ``'"'"'`` is an embedded quote),
#: then the line that records the final directory (``< /dev/null`` is optional). The
#: literal is the user's command.
_WRAPPER_EVAL = re.compile(
    r"eval '(?P<literal>(?:[^']|'\\''|'\"'\"')*)'(?: < /dev/null)? && pwd -P >\| "
    r"/tmp/claude-[0-9a-f]+-cwd\s*$"
)

#: Where a ``$`` test ends a word. Not ``{}()``: ``${X:+...}`` inside a value still parses.
_DOLLAR_WORD_BREAKS = re.compile(r"[\s;&|]+")

#: A non-empty ``BASH_ENV=`` or ``ENV=`` entry: the shell sources that file, which can ``cd``.
_STARTUP_FILE_VARIABLE = re.compile(r"(?:^|[\s\x00])(?:BASH_ENV|ENV)=\S")

#: A ``NAME=`` word: its value may hold ``$`` (``PATH=/x/bin:$PATH``) and runs nothing.
_ASSIGNMENT_WORD = re.compile(r"[A-Za-z_]\w*=")

#: Where one shell word ends besides whitespace.
_WORD_BREAKS = re.compile(r"[\s;&|(){}<>]+")

#: A word that runs the text of a variable or a file.
_CODE_RUNNING_WORDS = frozenset({"eval", "source", "."})

#: The prefix of a function exported through the environment.
_EXPORTED_FUNCTION = "BASH_FUNC_"


def _split_claude_wrapper(command_line: str) -> tuple[str, str] | None:
    """The ``(prelude, user command)`` of a Claude Code wrapper line, else ``None``.

    A wrapper starts with ``bash -c source <snapshot>`` and ends with the
    ``eval '<literal>' < /dev/null && pwd -P >| /tmp/claude-<hex>-cwd`` line. The
    text between is Claude Code's prelude; the decoded literal is the command.
    """
    start = _WRAPPER_START.match(command_line)
    if start is None:
        return None
    end = _WRAPPER_EVAL.search(command_line, start.end())
    if end is None:
        return None
    literal = end.group("literal").replace("'\\''", "'").replace("'\"'\"'", "'")
    return command_line[start.end() : end.start()], literal


def _word_runs_code(word: str) -> bool:
    """Whether a shell word names ``eval``, ``source`` or ``.`` (any quoting, any backslash)."""
    return re.sub(r"['\"\\]", "", word) in _CODE_RUNNING_WORDS


def _runs_unseen_code(command_line: str, environment: str) -> bool:
    """Whether the process may run code its own text does not show, which may move the base.

    Deny by default: for a recognised Claude Code wrapper only the user's command
    (its eval literal) is judged, otherwise the whole line; it is released only
    when everything judged is visible text. It holds on a
    backtick, on the word ``eval``, ``source`` or ``.`` in any quoting, on a
    ``$`` outside the value of a ``NAME=value`` word (a run-time command name or
    argument), and on any exported function in the environment (``BASH_FUNC_``).
    A list of statement starts can never be complete; a false hold only delays
    cleanup by the life of the process.
    """
    if _EXPORTED_FUNCTION in environment or _STARTUP_FILE_VARIABLE.search(environment):
        return True
    text = command_line
    split = _split_claude_wrapper(command_line)
    if split is not None:
        # The prelude is Claude Code's own text, fixed by the release and not by the
        # user's command (which is only the literal), so the word rule would hold on
        # its own `$` and `eval`. A directory change in it is held by the caller,
        # which searches the whole line for :data:`_BASE_CHANGE`.
        _, text = split
    if "`" in text:
        return True
    if any(_word_runs_code(word) for word in _WORD_BREAKS.split(text)):
        return True
    return any(
        "$" in word and not _ASSIGNMENT_WORD.match(word) for word in _DOLLAR_WORD_BREAKS.split(text)
    )


#: A single ``&`` backgrounds the statement before it (the ``cd`` runs in a subshell);
#: ``&&``, ``>&``, ``&>`` and ``2>&1`` are not lone.
_LONE_AMPERSAND = re.compile(r"(?<![&>])&(?![&>])")

#: Text that can build a path at run time: ``$`` (but not ``$?``), a backtick or ``~``.
_RUNTIME_PATH = re.compile(r"\$(?!\?)|`|~")

#: An absolute path token in a command (after start or a non-name character).
_ABSOLUTE_TOKEN = re.compile(r"(?<![\w.-])/[^\s;&|<>\"'`:=,()]*")


def _rest_may_name_root(rest: str, root: str) -> bool:
    """Whether ``rest`` could point a tool at ``root``: then a leading ``cd`` proves nothing.

    True for a lone ``&``, a run-time built path, or any absolute path token that
    is ``root``, inside it, or holds a glob or escape. A flag list can never be
    complete (``tmux -c``, ``just -d``), so this is the general rule.
    """
    if _LONE_AMPERSAND.search(rest) or _RUNTIME_PATH.search(rest):
        return True
    real_root = os.path.realpath(root)
    for token in _ABSOLUTE_TOKEN.findall(rest):
        if _DYNAMIC_PREFIX.search(token):
            return True
        real = os.path.realpath(token.rstrip("/") or "/")
        if real == real_root or path_is_relative_to(Path(real), Path(real_root)):
            return True
    return False


def _has_dotdot_word(rest: str) -> bool:
    """Whether ``rest`` holds ``..`` anywhere (``-c ../..``, ``--dir=..``, ``-d..``, ``a,..``).

    A substring test, not a component one: a flag glued to ``..`` climbs just
    as a separate word does, and a dotted name held by mistake only delays cleanup.
    """
    return ".." in rest


def _leading_cd_directory(command: str, root: str) -> str | None:
    """The literal absolute directory a command ``cd``s into first and never leaves, else ``None``.

    ``None`` when the first statement is not ``cd <literal absolute path>``
    joined by ``&&``, when the path has a ``..`` component, when anything after
    it could change the base directory (:data:`_BASE_CHANGE`), or when the rest
    could point a tool at ``root`` (:func:`_rest_may_name_root`): the leading
    ``cd`` then proves nothing.
    """
    found = _LEADING_CD.match(command)
    if found is None:
        return None
    target, rest = found.groups()
    if not target.startswith("/") or _DYNAMIC_PREFIX.search(target) or ".." in target.split("/"):
        return None
    if _BASE_CHANGE.search(rest) or _has_dotdot_word(rest) or _rest_may_name_root(rest, root):
        return None
    return target


def _bare_relative(before: str) -> bool:
    """Whether the needle after ``before`` starts a shell word, or follows ``./`` at one."""
    if not before or before[-1].isspace():
        return True
    return before.endswith("./") and (len(before) == 2 or before[-3].isspace())


#: ``PWD=<path>`` as a word of a process's command line and environment text.
_PWD_WORD = re.compile(r"(?:^|(?<=\s))PWD=(\S+)")


def _pwd_is_cwd(text: str, cwd: Path) -> bool:
    """Whether the text's one ``PWD=`` names the same directory as the process's ``cwd``.

    A process that called ``chdir()`` itself (a daemonising server moves to
    ``/``) keeps the ``PWD`` it started with, so a ``PWD`` that differs from
    the working directory read now shows the directory was left. A missing,
    ambiguous, relative or differing ``PWD`` proves nothing: ``False``.
    """
    values: set[str] = {found.group(1) for found in _PWD_WORD.finditer(text)}
    if len(values) != 1:
        return False
    (pwd,) = values
    return pwd.startswith("/") and os.path.realpath(pwd) == os.path.realpath(cwd)


def _cwd_elsewhere(command: str, needle: str, root: str, cwd: Path) -> bool:
    """Whether a bare relative ``needle`` in a command running in ``cwd`` resolves outside ``root``.

    Only a running process knows its working directory. The base the command's
    relative words were resolved against is the working directory read now only
    when the process has not changed it itself: its environment ``PWD`` must
    name that same directory (:func:`_pwd_is_cwd`), else this holds. The command
    must also hold nothing that can move the base directory
    (:data:`_BASE_CHANGE`, ``..``).
    The resolved needles are compared, so a symlinked ``untracked`` or ``scratch``
    that lands both in one place still holds.
    """
    if not _pwd_is_cwd(command, cwd):
        return False
    # A path named in the command line is resolved by that command line: an
    # environment that merely holds ``..`` or the word ``cd`` (``CDPATH``,
    # ``LESS``) moves nothing. A path named only in the environment (the command
    # line is ``eval "$CMD"``) is run by whatever the environment holds, so the
    # whole text is judged. Text with no separator is judged whole too.
    command_line, _, environment = command.partition(ENVIRON_SEPARATOR)
    if needle in command_line:
        command = command_line
    settled = _without_cd_to(command, needle, cwd)
    if (
        settled is None
        or _BASE_CHANGE.search(settled)
        or _has_dotdot_word(settled)
        or _runs_unseen_code(settled, environment)
    ):
        return False
    return os.path.realpath(cwd / needle) != os.path.realpath(Path(root) / needle)


def _without_cd_to(command: str, needle: str, cwd: Path) -> str | None:
    """``command`` with its first ``cd <cwd>`` taken out, or ``None`` when that is unsafe.

    A tool's shell wrapper starts a command with ``cd`` into the very directory
    the process is in now, so the ``cd`` moves nothing the reading has not seen.
    Without one the command is returned as it is. ``None`` when the needle is
    named before that ``cd`` (it was resolved against an earlier directory).
    """
    found = re.search(rf"\bcd\s+{re.escape(str(cwd))}(?=[\s&;'\"]|$)", command)
    if found is None:
        return command
    first = command.find(needle)
    if first != -1 and first < found.end():
        return None
    return command[: found.start()] + command[found.end() :]


def command_names_path(
    command: str,
    needle: str,
    *,
    itself: bool = False,
    root: str | None = None,
    cwd: Path | None = None,
) -> bool:
    """Whether ``command`` may name ``needle``; when unsure, it does.

    A false hold costs disk until the next sweep; a false release can break a
    running job. So the only text that does not name the needle is the needle
    followed by a file-name character (``rv-p625`` is not ``rv-p625b`` or
    ``rv-p625.bak``). Anything else after it — the end, a separator such as
    ``:`` ``,`` ``=`` ``}`` ``]`` ``)``, a quote, a backslash, whitespace —
    ends the path, and nothing before it is checked.

    A path inside the needle (``needle/child``) names it, unless ``itself`` is
    set: then only the needle itself counts (``needle``, ``needle/`` or
    ``needle/`` followed by anything but a file-name character, such as a
    glob), so a command writing one child of a directory is no hold on its
    siblings.

    A relative ``needle`` (one not starting with ``/``) is held wherever it
    appears unless the text before it is a literal absolute path that is not the
    checkout ``root`` (:func:`_points_elsewhere`): that path leads into another
    checkout that merely shares the tail. A bare relative token (``needle`` or
    ``./needle``) in a command that starts with ``cd <literal absolute path>``
    and never changes directory again resolves against that path
    (:func:`_leading_cd_directory`): it does not name the needle when that path
    is not ``root``. ``../`` is never resolved.

    ``cwd`` is the working directory of the process whose text ``command`` is
    (never given for a background record, which has none): a bare relative
    token then resolves against it (:func:`_cwd_elsewhere`), so a process
    running in the main checkout does not name the same-named path of a worktree.
    """
    start = command.find(needle)
    if start == -1:
        # Most process texts never mention the entry: skip the costlier checks below.
        return False
    relative = not needle.startswith("/")
    cd_elsewhere = False
    if relative and root is not None:
        cd_dir = _leading_cd_directory(command, root)
        # The resolved needle, not the directories: a symlinked ``untracked`` or
        # ``scratch`` in the other checkout can land the relative path in this one.
        cd_elsewhere = cd_dir is not None and os.path.realpath(
            Path(cd_dir) / needle
        ) != os.path.realpath(Path(root) / needle)
        if not cd_elsewhere and cwd is not None:
            cd_elsewhere = _cwd_elsewhere(command, needle, root, cwd)
    while start != -1:
        before = command[:start]
        if relative and (
            _points_elsewhere(before, root) or (cd_elsewhere and _bare_relative(before))
        ):
            start = command.find(needle, start + 1)
            continue
        end = start + len(needle)
        after = command[end] if end < len(command) else ""
        if after != "/" and after not in _NAME_CHARS:
            return True
        if after == "/":
            beyond = command[end + 1] if end + 1 < len(command) else ""
            if not itself or beyond not in _NAME_CHARS:
                return True
        start = command.find(needle, start + 1)
    return False


def _inside(path: Path, entry: Path) -> bool:
    return path_is_relative_to(path, entry)


#: A path component that climbs out of the directory it is written under.
PARENT_DIR = ".."


__all__ = [
    "ENVIRON_SEPARATOR",
    "NON_DUMPABLE_AGENT_COMMS",
    "PARENT_DIR",
    "PID_KEY",
    "PID_START_KEY",
    "PROC_ROOT",
    "RECORDED_AT_KEY",
    "ProcessCwdReading",
    "checkout_root",
    "command_names_path",
    "process_start_ticks",
    "read_process_cwds",
]
