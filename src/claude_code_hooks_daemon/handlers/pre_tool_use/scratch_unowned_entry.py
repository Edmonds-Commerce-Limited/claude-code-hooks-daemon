"""Refuse a scratch entry the TTL sweep could only age by ctime (Plan 00665 DESIGN-scratch-ttl.md).

Every scratch entry is ``ttl-<limit>/<unix>-<name>``, made by ``scratch new <name> --ttl
<limit>``. A write that would create a NEW first-level entry in a scratch root outside the four
``ttl-*`` folders, or a new entry in one of them without a valid stamp (the strict parser of
``core.scratch_ttl``), is a stray. So is a new stamped entry already past its limit (a re-created
directory of a swept day). ``scratch.sweep.unowned_entry`` decides the answer: ``block`` (the
default) denies under R-SCRATCH-UNOWNED-ENTRY, ``advise`` says the same and allows, ``off`` does
nothing.

A write INSIDE an entry that exists is never refused. It is advised when the entry is past its
limit (it goes at the next sweep), or is the session directory of an earlier UTC day (a path cached
across midnight). The scratch root is checked against :func:`scratch_root_for` from the checkout
holding it: a new entry in a worktree's own scratch, when the main tree's is proven, is refused
naming the main path; a root that fell back to the worktree is used, with the reason said.

Paths are normalised, so a ``..`` segment cannot hide an entry. A Bash command is read by the write
scan and the shared directory-creation scan; a command that names scratch but that the scans cannot
place is advised, never denied. Each write is read where the command's own ``cd`` leaves it. Where a
``cd`` may not have taken effect, the write is refused only when it is a stray in every place it may
run. A guard that cannot judge (git missing, an unreadable tree) advises and allows.
"""

import logging
import os
import posixpath
import re
import shlex
import time
from collections.abc import Callable
from itertools import zip_longest
from pathlib import Path, PurePosixPath
from typing import Any, Final, NamedTuple

from claude_code_hooks_daemon.config.models import ScratchConfig
from claude_code_hooks_daemon.constants import HandlerTag, HookInputField
from claude_code_hooks_daemon.constants.handlers import HandlerID
from claude_code_hooks_daemon.constants.paths import ProjectPath
from claude_code_hooks_daemon.constants.priority import Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.scratch_ttl import (
    LIMITS,
    NOT_A_CHECKOUT,
    TTL_FOLDERS,
    scratch_root_for,
    stamp_of,
)
from claude_code_hooks_daemon.core.utils import BashWriteTargets, scan_bash_write_targets
from claude_code_hooks_daemon.utils.cli_command import (
    daemon_cli_command,
    daemon_cli_command_for_docs,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_commit_parsing import SimpleCommand, simple_commands
from claude_code_hooks_daemon.utils.git_facts import landing_directories
from claude_code_hooks_daemon.utils.git_invocation_directory import placed_moves
from claude_code_hooks_daemon.utils.path_predicates import path_is_dir
from claude_code_hooks_daemon.utils.scratch_dir import project_dir_path
from claude_code_hooks_daemon.utils.scratch_dir_creation import directory_creating_targets
from claude_code_hooks_daemon.utils.shell_expansion import (
    TooManyToEnumerateError,
    expand_braces,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    expand_known_variables,
    substitute_known_variables,
    variable_states,
)

logger = logging.getLogger(__name__)

_MODE_OFF: Final[str] = "off"
_MODE_BLOCK: Final[str] = "block"
_ROOT_PARTS: Final[tuple[str, ...]] = PurePosixPath(ProjectPath.SCRATCH_DIR).parts
_EXEMPT_NAMES: Final[frozenset[str]] = frozenset({".gitignore"})
_SESSION_DIR: Final[re.Pattern[str]] = re.compile(r"[0-9]{10}-s-([0-9]{8})-(.+)", re.ASCII)
#: ``eval`` in command position: at the start, or after a separator.
_EVAL: Final[re.Pattern[str]] = re.compile(r"(?:^|[;&|(\n]|\$\()\s*eval\s")
_MOVES: Final[re.Pattern[str]] = re.compile(r"\b(?:cd|pushd)\b")
#: Stands for a directory nobody can name. A target that is the same read from here and from the
#: session's own directory does not depend on it; it is deep enough for any run of ``..``.
_NOWHERE: Final[Path] = Path("/", *(["unplaced-directory"] * 32))

_RULE = Rule(
    rule_id=RuleID.SCRATCH_UNOWNED_ENTRY,
    blocked=(
        "a new scratch entry that is not `ttl-<limit>/<unix time>-<name>`, or one already past "
        "its limit (unless `scratch.sweep.unowned_entry` is `advise` or `off`)"
    ),
    why=(
        "Scratch is removed by its declared time limit, read from the stamp in the entry's name; "
        "an entry without one can only be aged by ctime"
    ),
    fix=(
        "Make the entry with `hooks-daemon scratch new <name> --ttl <limit>` (one of "
        f"{', '.join(LIMITS)}) and write inside the path it prints"
    ),
    verbose=(
        "WHY BLOCKED:\n"
        "Every scratch entry declares how long it lives: `scratch new <name> --ttl <limit>`\n"
        "makes untracked/scratch/ttl-<limit>/<unix time>-<name>, and the sweep removes it\n"
        "once that time is up. There is no keep: file anything worth keeping where git\n"
        "carries it."
    ),
)


def _normalised(path: object, cwd: object) -> PurePosixPath | None:
    """``path`` made absolute against ``cwd`` and normalised, else None for an odd path."""
    if not isinstance(path, str) or not path:
        return None
    pure = PurePosixPath(path)
    if not pure.is_absolute():
        if not isinstance(cwd, str) or not cwd:
            return None
        pure = PurePosixPath(cwd) / pure
    return PurePosixPath(posixpath.normpath(str(pure)))


def _split(path: PurePosixPath) -> tuple[Path, tuple[str, ...]] | None:
    """(the scratch root holding ``path``, the parts below it), else None outside every root."""
    parts = path.parts
    depth = len(_ROOT_PARTS)
    for index in range(len(parts) - depth + 1):
        if parts[index : index + depth] == _ROOT_PARTS:
            return Path(*parts[: index + depth]), parts[index + depth :]
    return None


class _Verdict:
    """What one path earns: a refusal, advice lines, or nothing."""

    def __init__(self) -> None:
        self.refusals: list[str] = []
        self.advice: list[str] = []


class _Write(NamedTuple):
    """One write of a command: the path it has in each place it may run.

    The first is where every ``cd`` took effect. ``settled`` says that place exists.
    """

    paths: tuple[str, ...]
    settled: bool = True


class _Reading(NamedTuple):
    """What a tool call writes, and whether part of it could not be placed."""

    writes: list[_Write]
    unplaced: bool


def _folders(text: str, cwd: Path) -> list[str]:
    """The entries ``text`` creates, a variable it sets itself read as its value."""
    spelled = expand_known_variables(text, variable_states(text).succeeded)
    return [str(target) for target in directory_creating_targets(spelled, cwd)]


def _spelled(write: _Write) -> list[_Write]:
    """``write`` once for each word of its brace groups, as the shell makes them.

    Raises :class:`TooManyToEnumerateError` when they cannot all be listed.
    """
    if not any("{" in path for path in write.paths):
        return [write]
    spellings = zip(*(expand_braces(path) for path in write.paths), strict=True)
    return [_Write(paths, write.settled) for paths in spellings]


def _scan(text: str, cwd: Path) -> tuple[BashWriteTargets, list[str]]:
    """The files ``text`` writes run in ``cwd``, and the directories it creates."""
    targets = scan_bash_write_targets(
        {
            HookInputField.TOOL_NAME: ToolName.BASH,
            HookInputField.TOOL_INPUT: {"command": text},
            HookInputField.CWD: str(cwd),
        }
    )
    return targets, _folders(text, cwd)


def _step_text(step: SimpleCommand, known: dict[str, str]) -> str:
    """``step`` as a command of its own, after the variables the whole command sets."""
    words = [f"{name}={shlex.quote(value)};" for name, value in known.items()]
    words.extend(shlex.quote(word) for word in step.words)
    for operator, target in step.redirects:
        words.extend((operator, shlex.quote(target)))
    return " ".join(words)


def _read_steps(command: str, steps: list[SimpleCommand], start: Path) -> _Reading:
    """Each write of ``command`` in every directory its ``cd`` chain may leave it in.

    A write no step accounts for, or one after a ``cd`` nobody can place, is reported as
    unplaced: it never disappears, and is never refused. A command with a part nobody can read
    is unplaced as a whole, its readable part too: the steps of such a text are guesses.
    """
    whole, whole_folders = _scan(command, start)
    if whole.unreadable:
        return _Reading([], True)
    known = variable_states(command).succeeded
    writes: list[_Write] = []
    unplaced = False
    seen: set[str] = set()
    for step in steps:
        moves = [
            None if move is None else (substitute_known_variables(move, known) or move)
            for move in step.directory
        ]
        placed, problem = placed_moves(moves, start)
        optional = 0 if step.moves_certain else len(placed)
        if not moves:
            places: tuple[Path, ...] = (start,)
        elif problem is not None:
            places = (start, _NOWHERE)
        else:
            places = landing_directories(placed, optional, start) or (start, _NOWHERE)
        text = _step_text(step, known)
        found: list[list[str]] = []
        for place in places:
            targets, folders = _scan(text, place)
            found.append([*targets.paths, *folders])
            seen.update(written for _path, written in targets.written_as)
            seen.update(targets.unresolved)
            seen.update(Path(folder).name for folder in folders)
            unplaced = unplaced or bool(targets.unreadable or targets.unresolved)
        for row in zip_longest(*found):
            paths = tuple(dict.fromkeys(path for path in row if path is not None))
            if _NOWHERE in places and len(paths) > 1:
                unplaced = True
            else:
                writes.append(_Write(paths, path_is_dir(places[0], unreadable_means=False)))
    # What is made before the first move, in a substitution too, has one certain place.
    move = _MOVES.search(command)
    for folder in _folders(command[: move.start()], start) if move else ():
        if Path(folder).name not in seen:
            seen.add(Path(folder).name)
            writes.append(_Write((folder,)))
    named = {written for _path, written in whole.written_as} | set(whole.unresolved)
    lost = not (named | {Path(folder).name for folder in whole_folders}) <= seen
    return _Reading(writes, unplaced or lost)


def _utc_day(now: float) -> str:
    return time.strftime("%Y%m%d", time.gmtime(now))


def _todays_session_dir(folder: Path, session_id: object, now: float) -> Path | None:
    if not isinstance(session_id, str) or not session_id:
        return None
    wanted = re.compile(rf"[0-9]{{10}}-s-{_utc_day(now)}-{re.escape(session_id)}", re.ASCII)
    try:
        return next((c for c in sorted(folder.iterdir()) if wanted.fullmatch(c.name)), None)
    except OSError as exc:
        log_and_continue(logger, exc, reason="today's session directory is named only if found")
        return None


def _judge_inside(
    root: Path, rest: tuple[str, ...], now: float, session_id: object, verdict: _Verdict
) -> None:
    """Judge a path ``root/rest`` below a scratch root whose resolution is already settled."""
    command = daemon_cli_command("scratch", "new")
    first = rest[0]
    if first in _EXEMPT_NAMES or first in (".", ".."):
        return
    limit = TTL_FOLDERS.get(first)
    if limit is None:
        if not os.path.lexists(root / first):
            verdict.refusals.append(
                f"{root / first} would be a new scratch entry outside the four time-limit "
                f"folders. Make it with `{command} <name> --ttl <limit>` (one of "
                f"{', '.join(LIMITS)}) and write inside the path it prints."
            )
        return
    if len(rest) == 1:
        return
    entry = root / first / rest[1]
    stamp = stamp_of(rest[1], now=now)
    if os.path.lexists(entry):
        if stamp is not None and stamp + limit < now:
            verdict.advice.append(
                f"{entry} is past its limit and is removed at the next sweep. Make a fresh "
                f"entry with `{command} <name> --ttl <limit>` for work still to come."
            )
        session = _SESSION_DIR.fullmatch(rest[1]) if first == "ttl-24h" else None
        if session is not None and session.group(1) < _utc_day(now):
            today = _todays_session_dir(root / first, session_id, now)
            where = str(today) if today is not None else f"in {root / first}"
            verdict.advice.append(
                f"{entry} is the session directory of an earlier day. Today's is {where}; "
                f"or make an entry with `{command} <name> --ttl <limit>`."
            )
        return
    if stamp is None:
        verdict.refusals.append(
            f"{entry} would be a new entry with no valid stamp: the name must start with the "
            f"unix time and a dash. Make it with `{command} <name> --ttl <limit>` (one of "
            f"{', '.join(LIMITS)}) and write inside the path it prints."
        )
    elif stamp + limit < now:
        verdict.refusals.append(
            f"{entry} would be a new entry already past its limit, so the next sweep would "
            f"remove it. Make a fresh one with `{command} <name> --ttl <limit>`."
        )


class ScratchUnownedEntryHandler(PreToolUseHandlerBase):
    """Refuse (or advise on) a write making a scratch entry the TTL sweep cannot age."""

    #: The refusal names no way to switch the guard off.
    advertises_disable = False

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.SCRATCH_UNOWNED_ENTRY,
            priority=Priority.SCRATCH_UNOWNED_ENTRY,
            terminal=True,
            tags=[HandlerTag.ADVISORY, HandlerTag.WORKFLOW],
        )
        # Overwritten by the registry with the project's ``scratch`` block.
        self._scratch: ScratchConfig = ScratchConfig()
        #: The clock seam: wall-clock seconds, as the stamps are.
        self._now: Callable[[], float] = time.time
        #: The verdict ``matches`` reached, kept for the ``handle`` of the same call.
        self._judged: tuple[dict[str, Any], _Verdict] | None = None

    def _mode(self) -> str:
        return str(self._scratch.sweep.unowned_entry)

    def _read(self, hook_input: dict[str, Any]) -> _Reading:
        """Every path the tool writes, and whether a Bash command named scratch unplaceably."""
        tool_input = hook_input.get(HookInputField.TOOL_INPUT)
        if not isinstance(tool_input, dict):
            return _Reading([], False)
        if hook_input.get(HookInputField.TOOL_NAME) in (ToolName.WRITE, ToolName.EDIT):
            path = tool_input.get("file_path")
            return _Reading([_Write((path,))] if isinstance(path, str) else [], False)
        command = tool_input.get("command")
        if not isinstance(command, str) or not command:
            return _Reading([], False)
        cwd = hook_input.get(HookInputField.CWD)
        start = Path(cwd) if isinstance(cwd, str) and cwd else None
        steps = (
            simple_commands(command, bodies_follow_cd=True)
            if start is not None and start.is_absolute() and _MOVES.search(command)
            else []
        )
        if start is not None and any(step.directory for step in steps):
            reading = _read_steps(command, steps, start)
        else:
            targets = scan_bash_write_targets(hook_input)
            paths = list(targets.paths)
            if start is not None:
                paths.extend(_folders(command, start))
            reading = _Reading(
                [_Write((path,)) for path in paths],
                bool(targets.unreadable or targets.unresolved),
            )
        # Advice only for a write the scans could not place: a mere mention (a message body,
        # grep, echo) writes nothing. Code built at run time by eval is never placed at all.
        unplaced = ProjectPath.SCRATCH_DIR in command and (
            reading.unplaced or _EVAL.search(command) is not None
        )
        return _Reading(reading.writes, unplaced)

    def _verdict(self, hook_input: dict[str, Any]) -> _Verdict:
        """The verdict on every write; a stray in only some of its places is advice."""
        verdict = _Verdict()
        cwd = hook_input.get(HookInputField.CWD)
        session_id = hook_input.get(HookInputField.SESSION_ID)
        now = self._now()
        writes, unplaced = self._read(hook_input)
        spelled: list[_Write] = []
        for write in writes:
            try:
                spelled.extend(_spelled(write))
            except TooManyToEnumerateError as exc:
                log_and_continue(logger, exc, reason="too many names: advised, not judged")
                unplaced = True
        for write in spelled:
            first, *others = [self._judge(path, cwd, now, session_id) for path in write.paths]
            strays = [bool(judged.refusals) for judged in (first, *others)]
            if all(strays) or not any(strays) or (write.settled and not first.refusals):
                verdict.refusals.extend(first.refusals)
                verdict.advice.extend(first.advice)
            else:
                unplaced = True
        if unplaced:
            verdict.advice.append(
                "The scratch guard could not tell where this command writes under "
                f"{ProjectPath.SCRATCH_DIR}. Make entries with `scratch new <name> --ttl <limit>` "
                "and write inside the path it prints. The sweep cleans only the scratch folder at "
                "the top of a checkout, never one made below a subfolder."
            )
        return verdict

    def _judge(self, raw: str, cwd: object, now: float, session_id: object) -> _Verdict:
        """The verdict on one path, read from ``cwd`` when it is relative."""
        verdict = _Verdict()
        normal = _normalised(raw, cwd)
        located = _split(normal) if normal is not None else None
        if located is None or not located[1]:
            return verdict
        root, rest = located
        try:
            resolved, reason = scratch_root_for(root.parent.parent)
        except (OSError, ValueError) as exc:
            log_and_continue(logger, exc, reason="a scratch root that cannot be resolved")
            verdict.advice.append(
                f"The scratch guard could not judge {normal} ({type(exc).__name__}); make "
                "entries with `scratch new <name> --ttl <limit>`."
            )
        else:
            if reason != NOT_A_CHECKOUT and os.path.realpath(resolved) != os.path.realpath(root):
                if not os.path.lexists(root.joinpath(*rest[:2])):
                    command = daemon_cli_command("scratch", "new")
                    verdict.refusals.append(
                        f"{normal} is in this worktree's own scratch, but this checkout's scratch "
                        f"is {resolved}. Make the entry with `{command} <name> --ttl <limit>`, "
                        "which puts it there."
                    )
            else:
                if reason is not None and reason != NOT_A_CHECKOUT:
                    verdict.advice.append(f"This checkout's own scratch is used: {reason}.")
                _judge_inside(root, rest, now, session_id, verdict)
        return verdict

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """True when the mode is not ``off`` and a write earns a refusal or advice."""
        if self._mode() == _MODE_OFF:
            return False
        verdict = self._verdict(hook_input)
        fires = bool(verdict.refusals or verdict.advice)
        self._judged = (hook_input, verdict) if fires else None
        return fires

    def get_rules(self) -> list[Rule]:
        """The rule the ``block`` mode denies under."""
        return [_RULE]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny a stray in ``block`` mode (advise in ``advise``); advise on the rest."""
        if self._mode() == _MODE_OFF:
            return GatingResult(decision=Decision.ALLOW)
        judged, self._judged = self._judged, None
        same_call = judged is not None and judged[0] is hook_input
        verdict = judged[1] if judged is not None and same_call else self._verdict(hook_input)
        advice = list(dict.fromkeys(verdict.advice))
        if not verdict.refusals:
            return GatingResult(decision=Decision.ALLOW, context=advice)
        refusals = " ".join(dict.fromkeys(verdict.refusals))
        if self._mode() == _MODE_BLOCK:
            return GatingResult(
                decision=Decision.DENY,
                reason=f"{RuleFormatter().verbose(_RULE)}\n\n{refusals}",
                rule=_RULE.rule_id,
            )
        return GatingResult(decision=Decision.ALLOW, context=[refusals, *advice])

    def get_claude_md(self) -> str | None:
        command = daemon_cli_command_for_docs("scratch", "new")
        return (
            "## scratch_unowned_entry — every scratch entry declares its time limit\n\n"
            f"Make each entry with `{command} <name> --ttl <limit>` (one of "
            f"{', '.join(LIMITS)}) and write inside the path it prints: "
            "`untracked/scratch/ttl-<limit>/<unix time>-<name>`. The sweep removes it once that "
            "time is up; there is no keep, so file anything worth keeping where git carries it. "
            "A write making any other new entry in `untracked/scratch/` is denied under "
            "R-SCRATCH-UNOWNED-ENTRY (`scratch.sweep.unowned_entry`: `block` by default, "
            "`advise` or `off`). A write inside an existing entry is never refused."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """A Write straight into the scratch root is denied by default; advised under ``advise``."""
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        target = project_dir_path("untracked", "scratch", "acceptance-unowned-entry.txt")
        probe = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={"file_path": target, "content": "unowned\n"},
        )
        return [
            AcceptanceTest(
                title="Write a new file directly in the scratch root",
                command=probe.as_instruction(),
                tool_payload=probe,
                description="Denied under R-SCRATCH-UNOWNED-ENTRY, naming `scratch new --ttl`",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"R-SCRATCH-UNOWNED-ENTRY", r"scratch new"],
                safety_notes="The write is denied, so nothing is written.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Write a new file directly in the scratch root under advise mode",
                command=probe.as_instruction(),
                description=(
                    "With `scratch.sweep.unowned_entry: advise`, the same write is allowed with "
                    "the refusal's text as advice"
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[r"scratch new"],
                test_type=TestType.ADVISORY,
                recommended_model=RecommendedModel.HAIKU,
                harness_cannot_produce=(
                    "The advice needs `scratch.sweep.unowned_entry: advise`, and the shipped "
                    "default is `block`, so a probe against the running daemon can only reach "
                    "the deny. Covered by "
                    "tests/unit/handlers/pre_tool_use/test_scratch_unowned_entry.py."
                ),
            ),
        ]
