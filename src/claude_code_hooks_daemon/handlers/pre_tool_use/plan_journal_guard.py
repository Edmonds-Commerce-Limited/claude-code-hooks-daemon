"""PlanJournalGuardHandler - a journal entry reaches a day-file only through the tool.

Plan 00461. ``mkplan.bash --journal <plan> <category> <body-file>`` reads the
real UTC clock and writes the entry heading itself, so the timestamp cannot be
guessed. In one session a coordinator and five sub-agents still appended every
entry by hand, and one heredoc entry was stamped 40 minutes ahead of the clock.
Because the journal is append-only, that entry could only be corrected once
the clock had passed the wrong time (ledger 00422 N3 and N21). An advisory, in
effect, already existed and changed nothing, so this handler DENIES and names
the exact command for the plan in question.

One advisory rides along (ledger 00474 N345): ``git checkout|restore --ours|--theirs``
of a day-file overwrites it with one side and loses the other side's entries.
It is not denied, because those entries survive in the other commit and keeping
one side is sometimes right; the result is an ALLOW whose context names
``mkplan.bash --resolve-conflict``, the union route. Only where the checkout's
scaffolder offers that mode.

Every checkout is guarded, not just this one. A worktree under
``untracked/worktrees/`` or ``.claude/worktrees/`` sends its sub-agents' hooks
to the MAIN daemon, so a day-file is located with
``core.worktree_paths.enclosing_checkout`` and the command printed is THAT
checkout's ``mkplan.bash``, as an absolute path.

Two surfaces, both keyed on the journal file a call would write: a legacy
day-file directly in ``JOURNAL/``, or an entry file one folder down
(``JOURNAL/YYYY-MM-DD/<entry>.md``, Plan 00543).

* ``Write``/``Edit``: denied when it creates a journal file, and when it
  changes an existing one in any way. Any added line is denied, not only an
  added heading, because text appended under the last entry inherits that
  entry's stamp. Headings come from ``plan_qa.model.journal_entry_headings``,
  the parser the journal checks use. A removal or rewrite is denied too (N524,
  ledger 00474: fail closed in the destructive direction). Two exceptions:
  removing only conflict-marker lines, which keeps both sides' entries, and a
  result byte-identical to the committed (HEAD) file, which can only undo.
* ``Bash``: denied when the command writes into a day-file by any route
  ``handlers.utils.bash_file_writes`` finds: a redirect, ``tee``, a heredoc, a
  copy, an in-place editor, a program handed to an interpreter (inline, on a
  heredoc, or behind a wrapper), a patch, a link. ``git`` relocations are never
  judged (``git mv`` of a plan folder into ``Completed/``), and the one write
  allowed is the exact restore ``git show HEAD:<p> > <p>``.

A destination it cannot place (Plan 00478) is ALLOWED with an advisory: one
built at run time (``$(date …)``, a variable, a glob), or a relative one after a
``cd``, when it visibly names a day-file (``NNNNN-Journal-``) or any part after
a ``JOURNAL/`` directory is built at run time (``JOURNAL/$(date -u +%F)/x.md``),
and text the write analysis could not read. The guard cannot tell whether such
a write lands in a journal, so it warns. A command that ALSO writes a literal
day-file or ``JOURNAL/`` target is still denied, wherever the unplaced
destination sits in it.

Gated as ``plan_number_helper`` is: the plan workflow is on and the checkout's
scaffolder is deployed. That scaffolder must also offer ``--journal``, and the
journal template it needs must be present, so no client is told to use a tool
it lacks. Journalling switched off, or kept in a directory other than
``JOURNAL/``, also stands the guard down. Each of those is logged once at INFO,
because a guard that turns itself off must say so.
"""

import logging
import os.path
import re
import secrets
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
    ToolName,
)
from claude_code_hooks_daemon.constants.paths import ProjectPath
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.scratch_ttl import scratch_root_for
from claude_code_hooks_daemon.core.utils import expand_home, get_bash_command, get_file_path
from claude_code_hooks_daemon.core.worktree_paths import enclosing_checkout
from claude_code_hooks_daemon.handlers.utils.bash_file_writes import bash_file_writes
from claude_code_hooks_daemon.handlers.utils.would_be_content import would_be_content
from claude_code_hooks_daemon.install.plan_workflow import JOURNAL_TEMPLATE_NAME
from claude_code_hooks_daemon.plan_qa.checks.common import plan_number_for_folder
from claude_code_hooks_daemon.plan_qa.model import (
    JOURNAL_CATEGORIES,
    MKPLAN_SCRIPT_NAME,
    journal_entry_headings,
    only_conflict_markers_removed,
    parse_journal_dayfile_name,
)
from claude_code_hooks_daemon.plan_qa.types import DEFAULT_JOURNAL_DIR_NAME, JOURNAL_MODE_OFF
from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.git_facts import GitFactsBase
from claude_code_hooks_daemon.utils.path_predicates import (
    TextOrReason,
    path_is_file,
    read_text_or_reason,
)
from claude_code_hooks_daemon.utils.unknown_verdict import unknown_verdict_allow

logger = logging.getLogger(__name__)

#: The scaffolder's journal mode. Its presence in the deployed script is the
#: proof that the remedy this handler prints actually exists there.
_JOURNAL_FLAG: Final[str] = "--journal"

#: The scaffolder's conflict mode, named by the advisory on a `git checkout --ours`.
_RESOLVE_CONFLICT_FLAG: Final[str] = "--resolve-conflict"

#: `git checkout|restore --ours|--theirs <path>` overwrites a conflicted file
#: with one side, so the other side's journal entries are lost.
_GIT: Final[str] = "git"
_GIT_CONFLICT_SUBCOMMANDS: Final[frozenset[str]] = frozenset({"checkout", "restore"})
_CONFLICT_SIDE_FLAGS: Final[frozenset[str]] = frozenset({"--ours", "--theirs"})
_GIT_DIRECTORY_OPTION: Final[str] = "-C"
_GIT_GLOBAL_OPTIONS_WITH_VALUE: Final[frozenset[str]] = frozenset({"-C", "-c"})
#: What the tokeniser returns for `;`, `&&`, `||`, `|` (and `(`/`)`/`&`).
_SEGMENT_PUNCTUATION: Final[frozenset[str]] = frozenset(";&|()")

#: Decode policy for the files this handler reads: it looks only for ASCII
#: markers and headings, so a replaced byte can neither create nor hide one.
_DECODE_REPLACE: Final[str] = "replace"

#: A Bash command without one of these cannot write a day-file. A cheap
#: prefilter run on every Bash call; the patch words let a patch file that
#: names a day-file be read.
_BASH_PREFILTER_RE: Final[re.Pattern[str]] = re.compile(
    r"-Journal-|" + DEFAULT_JOURNAL_DIR_NAME + r"|\bpatch\b|\bapply\b"
)

#: A day-file named in a token, wherever the rest of the token came from.
_DAYFILE_MENTION_RE: Final[re.Pattern[str]] = re.compile(r"(?:^|/)(\d{1,5})-Journal-")
#: The plan folder above a `JOURNAL/` directory named in a token.
_PLAN_FOLDER_MENTION_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|/)(\d{1,5})-[A-Za-z][^/]*/" + DEFAULT_JOURNAL_DIR_NAME + r"(?:/|$)"
)

#: What separates words in text the tokeniser could not read.
_UNREADABLE_WORD_BREAK_RE: Final[re.Pattern[str]] = re.compile(r"[\s'\"`;&|<>()=]+")

#: Characters meaning the shell builds the token at run time.
_EXPANSION_CHARACTERS: Final[tuple[str, ...]] = ("$", "*", "?", "`", "{", "[")
_HOME_PREFIX: Final[str] = "~"
_PATH_SEPARATOR: Final[str] = "/"

#: The one restore shape allowed: `git show HEAD:<p> > <p>`, five words.
_GIT_SHOW: Final[str] = "show"
_HEAD_BLOB_PREFIX: Final[str] = "HEAD:"
_REDIRECT_TRUNCATE: Final[str] = ">"
_HEAD_RESTORE_WORD_COUNT: Final[int] = 5

#: The one move allowed: `mv <src> <dst>`, three words, no flags (Plan 00650 Task 2.5c).
_MV: Final[str] = "mv"
_MOVE_WORD_COUNT: Final[int] = 3

#: A stamped entry file name: `HHMMSSZ-<category>-<hex>.md`, as `mkplan.bash --journal` writes it.
_STAMPED_ENTRY_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^\d{6}Z-[a-z][a-z-]*-[0-9a-f]+\.md$")

#: Shown in place of a number the command did not reveal.
_PLAN_NUMBER_PLACEHOLDER: Final[str] = "<plan-number>"

#: Fresh body-file name per deny (unix stamp plus a random suffix), so a second
#: entry is never written over the first one's file (ledger 00422 N29). It lies in
#: a time-limit folder: the scratch guard refuses a new file anywhere else.
_BODY_FILE_FOLDER: Final[str] = "ttl-60m"
_BODY_FILE_SUFFIX_BYTES: Final[int] = 2


@dataclass(frozen=True)
class _JournalTarget:
    """A day-file a call would write, and the checkout whose tool appends to it."""

    display: str
    plan_number: int | None
    checkout: Path
    placed: bool = True
    #: A `git checkout --ours/--theirs` of the day-file: advised on, never denied.
    conflict_checkout: bool = False
    #: The call removes or rewrites existing journal content (N524).
    destructive: bool = False


class PlanJournalGuardHandler(PreToolUseHandlerBase):
    """Deny a journal entry written by hand rather than through `mkplan.bash --journal`."""

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.PLAN_JOURNAL_GUARD,
            priority=Priority.PLAN_JOURNAL_GUARD,
            terminal=True,
            tags=[HandlerTag.WORKFLOW, HandlerTag.BLOCKING, HandlerTag.PLANNING],
        )
        self._workspace_root: Path = ProjectContext.project_root()
        # Injected by the registry for PLANNING-tagged handlers.
        self._track_plans_in_project: str | None = None
        self._plan_qa: Any = None
        self._inert_logged: set[str] = set()

        self._rule = Rule(
            rule_id=RuleID.JOURNAL_HAND_WRITTEN_ENTRY,
            blocked="a plan journal entry written by hand, or existing journal content "
            "changed (Edit/Write/Bash into a JOURNAL/ day-file or entry file)",
            why="Only `mkplan.bash --journal` stamps the real UTC time; hand-typed "
            "stamps have landed 40 minutes in the future",
            fix="Write the entry body to a fresh file in your scratch session directory "
            "(under untracked/scratch/ttl-24h/, removed after 24 hours), then run "
            "`mkplan.bash --journal <plan> <category> <body-file>`; the journal entry, "
            "not the body file, is what git keeps",
            verbose=(
                "`mkplan.bash --journal` reads the real UTC clock and writes the "
                "`## HH:MM · category · REF` heading itself, so a guessed time "
                "cannot get in. A hand-typed one did: a heredoc entry was stamped "
                "09:50 when the clock read 09:11, 40 minutes in the future. The "
                "journal is append-only, so a wrong stamp can only be corrected "
                "by a later entry, and only once the clock has passed the wrong "
                "time. This applies to every agent and every sub-agent, in every "
                "worktree, and to archived plans too."
            ),
        )
        self._formatter = RuleFormatter()

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's deny path."""
        return [self._rule]

    # ------------------------------------------------------------------
    # I/O seams
    # ------------------------------------------------------------------

    def _read_text(self, path: Path) -> TextOrReason:
        """Every read this handler makes (a day-file, a scaffolder, a patch)."""
        return read_text_or_reason(path, errors=_DECODE_REPLACE)

    def _file_state(self, path: Path) -> bool | None:
        """Whether ``path`` is a file; None when it cannot be stat'ed."""
        return path_is_file(path, unreadable_means=None)

    # ------------------------------------------------------------------
    # Gate
    # ------------------------------------------------------------------

    def _log_inert(self, condition: str) -> None:
        """Say once why the guard is off, so its silence can be explained."""
        if condition in self._inert_logged:
            return
        self._inert_logged.add(condition)
        logger.info(
            "plan_journal_guard: inert (%s); a hand-written journal entry is not denied",
            condition,
        )

    def _plan_dir(self) -> str | None:
        """The plan directory guarded, or None when journalling policy is off.

        The scaffolder writes into a directory named `JOURNAL`. A project that
        configures another name keeps its journals somewhere `--journal` never
        writes, so naming the tool there would move entries to a different
        folder than the one being written. The handler stands down instead.
        """
        plan_dir = self._track_plans_in_project
        if plan_dir is None:
            return None
        journal = getattr(self._plan_qa, "journal", None)
        if journal is None:
            return plan_dir
        if not journal.enabled:
            self._log_inert("plan_workflow.qa.journal.enabled is false")
            return None
        if journal.mode == JOURNAL_MODE_OFF:
            self._log_inert(f"plan_workflow.qa.journal.mode is {JOURNAL_MODE_OFF}")
            return None
        if journal.dir_name != DEFAULT_JOURNAL_DIR_NAME:
            self._log_inert(
                f"plan_workflow.qa.journal.dir_name is {journal.dir_name!r}, and "
                f"`mkplan.bash {_JOURNAL_FLAG}` writes only into {DEFAULT_JOURNAL_DIR_NAME}/"
            )
            return None
        return plan_dir

    def _remedy_is_deployed(self, plan_root: Path, flag: str = _JOURNAL_FLAG) -> bool:
        """Whether `mkplan.bash <flag>` exists in this checkout and can run.

        Read only once a call has already been found to target a day-file, so
        the cost falls on the rare matching call and never on ordinary traffic.
        """
        template = plan_root / JOURNAL_TEMPLATE_NAME
        if self._file_state(template) is not True:
            self._log_inert(f"{template} is missing, so `mkplan.bash {flag}` cannot run")
            return False
        script = plan_root / MKPLAN_SCRIPT_NAME
        if self._file_state(script) is not True:
            self._log_inert(f"{script} is missing")
            return False
        read = self._read_text(script)
        if read.text is None:
            logger.warning(
                "plan_journal_guard: cannot read %s (%s); standing down rather "
                "than naming a remedy that may not exist",
                script,
                read.reason,
            )
            return False
        if flag not in read.text:
            self._log_inert(f"{script} has no {flag} mode")
            return False
        return True

    # ------------------------------------------------------------------
    # Target resolution
    # ------------------------------------------------------------------

    def _dayfile_target(self, raw: str, cwd: Any, plan_dir: str) -> _JournalTarget | None:
        """``raw`` as a day-file under some checkout's plan tree, else None."""
        if raw.startswith(_HOME_PREFIX):
            expanded = expand_home(raw)
            if expanded is None:
                return None
            raw = expanded
        candidate = Path(raw)
        if not candidate.is_absolute():
            if not isinstance(cwd, str) or not cwd:
                return None
            candidate = Path(cwd) / candidate
        located = enclosing_checkout(os.path.normpath(candidate), self._workspace_root)
        if located is None:
            return None
        checkout, relative = located

        plan_parts = Path(plan_dir).parts
        if relative.parts[: len(plan_parts)] != plan_parts:
            return None
        if relative.parent.name == DEFAULT_JOURNAL_DIR_NAME:
            # A legacy day-file, directly in `JOURNAL/`.
            if parse_journal_dayfile_name(relative.name) is None:
                return None
            plan_folder = relative.parent.parent.name
        elif relative.parent.parent.name == DEFAULT_JOURNAL_DIR_NAME:
            # An entry file, one folder down (Plan 00543). Any folder name:
            # fail closed rather than trust the date shape.
            plan_folder = relative.parent.parent.parent.name
        else:
            return None
        plan_number = plan_number_for_folder(plan_folder)
        if plan_number is None:
            return None
        return _JournalTarget(display=str(relative), plan_number=plan_number, checkout=checkout)

    def _file_tool_target(self, hook_input: dict[str, Any], plan_dir: str) -> _JournalTarget | None:
        """The day-file a Write/Edit would add a line to, else None."""
        file_path = get_file_path(hook_input)
        if not file_path:
            return None
        target = self._dayfile_target(file_path, hook_input.get(HookInputField.CWD), plan_dir)
        if target is None:
            return None

        path = target.checkout / target.display
        exists = self._file_state(path)
        if exists is None:
            # Nothing to count against, and the tool call will meet the same
            # permission error itself.
            return None
        is_write = hook_input.get(HookInputField.TOOL_NAME) == ToolName.WRITE
        if not exists:
            if not is_write:
                return None
            # Creating a journal file is `--journal`'s job; the one exception
            # is putting back a committed file exactly as HEAD holds it.
            content = hook_input.get(HookInputField.TOOL_INPUT, {}).get("content")
            if isinstance(content, str) and content == self._head_text(target):
                return None
            return target

        read = self._read_text(path)
        if read.text is None:
            logger.warning(
                "plan_journal_guard: cannot read %s (%s); the tool call will meet "
                "the same error",
                path,
                read.reason,
            )
            return None
        before = read.text
        after = would_be_content(hook_input, current=before)
        if after is None:
            # An Edit whose old_string is absent fails with its own error.
            return None
        if after == before:
            return None
        if _non_blank_lines(after) > _non_blank_lines(before) or len(
            journal_entry_headings(after)
        ) > len(journal_entry_headings(before)):
            if after == self._head_text(target):
                return None
            return target
        # N524 (ledger 00474): nothing added, so this edit removes or rewrites
        # existing content. Fail closed, except for removing conflict-marker
        # lines (both sides' entries stay) and an exact restore to HEAD.
        if only_conflict_markers_removed(before, after):
            return None
        if after == self._head_text(target):
            return None
        return replace(target, destructive=True)

    def _head_text(self, target: _JournalTarget) -> str | None:
        """The committed (HEAD) content of a journal file; None when there is none."""
        return GitFactsBase(target.checkout).head_file_text(target.display)

    def _is_head_restore(
        self, command: str, cwd: str | None, target: _JournalTarget, plan_dir: str
    ) -> bool:
        """Whether ``command`` is exactly ``git show HEAD:<p> > <p>`` for ``target``.

        Only that one shape: it writes the committed bytes back over the same
        file, so it can only undo a change, never make one.
        """
        if not target.placed:
            return False
        lexer = linear_shlex.LinearShlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        try:
            words = list(lexer)
        except ValueError:
            return False
        if len(words) != _HEAD_RESTORE_WORD_COUNT or words[:2] != [_GIT, _GIT_SHOW]:
            return False
        source, redirect, destination = words[2:]
        if redirect != _REDIRECT_TRUNCATE or not source.startswith(_HEAD_BLOB_PREFIX):
            return False
        spec = source[len(_HEAD_BLOB_PREFIX) :]
        if spec.startswith((".", _PATH_SEPARATOR)) or not spec:
            # Relative to the cwd (`./`, `../`) or absolute: not the plain
            # repository-relative spelling this exemption is limited to.
            return False
        if os.path.normpath(spec) != os.path.normpath(target.display):
            return False
        placed = self._dayfile_target(destination, cwd, plan_dir)
        return placed is not None and (placed.checkout, placed.display) == (
            target.checkout,
            target.display,
        )

    def _is_entry_move(self, command: str, cwd: str | None, plan_dir: str) -> bool:
        """Whether `command` is exactly a plain `mv` of a stamped entry between checkouts.

        Plan 00650 Task 2.5(c). An entry stamped by `mkplan.bash --journal` in
        one checkout sometimes has to follow its work into another (main
        checkout to worktree). A move writes no stamp and changes no byte, so it
        cannot be the hand-typed entry this guard exists to stop. Allowed only
        when every condition below holds, because each closes a way round:

        - one `mv SRC DST`, no flags, no chaining (a chain could edit DST after);
        - both are placed entry files (one folder below `JOURNAL/`), not legacy
          day-files;
        - the plan-relative path is the same, in two different checkouts, so the
          move relocates an entry and invents none;
        - SRC exists and DST does not, so nothing is overwritten;
        - the committed (HEAD) tree of SRC's checkout does not hold SRC, so the
          move deletes nothing git keeps.
        """
        lexer = linear_shlex.LinearShlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        try:
            words = list(lexer)
        except ValueError:
            return False
        if len(words) != _MOVE_WORD_COUNT or words[0] != _MV:
            return False
        raw_source, raw_destination = words[1:]
        if raw_source.startswith("-") or raw_destination.startswith("-"):
            return False
        if _needs_expansion(raw_source) or _needs_expansion(raw_destination):
            return False
        source = self._dayfile_target(raw_source, cwd, plan_dir)
        destination = self._dayfile_target(raw_destination, cwd, plan_dir)
        if source is None or destination is None:
            return False
        if source.display != destination.display or source.checkout == destination.checkout:
            return False
        if Path(source.display).parent.parent.name != DEFAULT_JOURNAL_DIR_NAME:
            return False
        if _STAMPED_ENTRY_NAME_RE.match(Path(source.display).name) is None:
            return False
        if self._file_state(source.checkout / source.display) is not True:
            return False
        if self._file_state(destination.checkout / destination.display) is not False:
            return False
        return self._head_text(source) is None

    def _bash_target(self, hook_input: dict[str, Any], plan_dir: str) -> _JournalTarget | None:
        """The first day-file a Bash command would write into, else None."""
        command = get_bash_command(hook_input)
        if not command or not _BASH_PREFILTER_RE.search(command):
            return None
        raw_cwd = hook_input.get(HookInputField.CWD)
        cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd else None

        writes = bash_file_writes(command, cwd, self._read_text)
        unplaced: _JournalTarget | None = None
        for raw in writes.destinations:
            if _needs_expansion(raw) or (writes.directories and not _is_anchored(raw)):
                if _is_literal_journal_write(raw):
                    # `JOURNAL/` or a day-file name is spelled out: a journal
                    # write is certain, only the rest of the path is built later.
                    found = self._unplaced_target(raw, writes.directories, cwd, plan_dir)
                    return replace(found, placed=True)
                if unplaced is None and _could_name_dayfile(raw, writes.directories):
                    unplaced = self._unplaced_target(raw, writes.directories, cwd, plan_dir)
                continue
            target = self._dayfile_target(raw, cwd, plan_dir)
            if target is not None:
                # A placed day-file is a finding; an unplaced one seen earlier is not.
                return target
        # Text the analysis could not read may write anywhere: an unknown when it
        # names a day-file or a `JOURNAL/` directory (Plan 00466 N120, Plan 00478).
        for text in writes.unreadable:
            if unplaced is None and _could_mention_dayfile(text):
                unplaced = self._unplaced_target(text.strip(), writes.directories, cwd, plan_dir)
        return unplaced

    def _conflict_checkout_target(
        self, hook_input: dict[str, Any], plan_dir: str
    ) -> _JournalTarget | None:
        """The day-file a `git checkout --ours/--theirs` would overwrite, else None."""
        command = get_bash_command(hook_input)
        if not command or not _BASH_PREFILTER_RE.search(command):
            return None
        raw_cwd = hook_input.get(HookInputField.CWD)
        cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd else None
        for git_dir, raw in conflict_checkout_paths(command):
            base: str | None = cwd
            if git_dir is not None:
                base = git_dir if cwd is None else str(Path(cwd) / git_dir)
            target = self._dayfile_target(raw, base, plan_dir)
            if target is not None:
                return replace(target, conflict_checkout=True)
        return None

    def _unplaced_target(
        self, raw: str, directories: tuple[str, ...], cwd: str | None, plan_dir: str
    ) -> _JournalTarget:
        """A destination that names a day-file but cannot be placed exactly."""
        plan_number: int | None = None
        for text in (raw, *directories):
            match = _DAYFILE_MENTION_RE.search(text) or _PLAN_FOLDER_MENTION_RE.search(text)
            if match is not None:
                plan_number = int(match.group(1))
                break
        return _JournalTarget(
            display=raw,
            plan_number=plan_number,
            checkout=self._checkout_for(directories, cwd, plan_dir),
            placed=False,
        )

    def _checkout_for(self, directories: tuple[str, ...], cwd: str | None, plan_dir: str) -> Path:
        """The checkout a command works in: an absolute `cd`, else its cwd."""
        anchors = [d for d in directories if Path(d).is_absolute() and not _needs_expansion(d)]
        if cwd is not None:
            anchors.append(cwd)
        for anchor in anchors:
            located = enclosing_checkout(
                str(Path(anchor) / plan_dir / MKPLAN_SCRIPT_NAME), self._workspace_root
            )
            if located is not None:
                return located[0]
        return self._workspace_root

    # ------------------------------------------------------------------
    # Handler API
    # ------------------------------------------------------------------

    def _target(self, hook_input: dict[str, Any]) -> tuple[_JournalTarget, str] | None:
        """The day-file this call would write an entry into, with the plan dir."""
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        if tool_name not in (ToolName.WRITE, ToolName.EDIT, ToolName.BASH):
            return None
        plan_dir = self._plan_dir()
        if plan_dir is None:
            return None
        if tool_name == ToolName.BASH:
            raw_cwd = hook_input.get(HookInputField.CWD)
            cwd = raw_cwd if isinstance(raw_cwd, str) and raw_cwd else None
            command = get_bash_command(hook_input) or ""
            if _BASH_PREFILTER_RE.search(command) and self._is_entry_move(command, cwd, plan_dir):
                return None
            target = self._bash_target(hook_input, plan_dir)
            if target is not None:
                if self._is_head_restore(command, cwd, target, plan_dir):
                    return None
            else:
                target = self._conflict_checkout_target(hook_input, plan_dir)
        else:
            target = self._file_tool_target(hook_input, plan_dir)
        if target is None:
            return None
        flag = _RESOLVE_CONFLICT_FLAG if target.conflict_checkout else _JOURNAL_FLAG
        if not self._remedy_is_deployed(target.checkout / plan_dir, flag):
            return None
        return target, plan_dir

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Match a call that would write a journal entry by hand."""
        return self._target(hook_input) is not None

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny, naming the exact `--journal` command for that plan and checkout."""
        resolved = self._target(hook_input)
        # Precondition: matches() found a target on this same input.
        assert resolved is not None, "Handler called without matches check"
        target, plan_dir = resolved

        if target.conflict_checkout:
            script = target.checkout / plan_dir / MKPLAN_SCRIPT_NAME
            return GatingResult.allow(
                context=[
                    f"JOURNAL CONFLICT: `git checkout --ours/--theirs` on `{target.display}` "
                    "discards every entry the other side added to that day-file. "
                    "If you are resolving a merge conflict, keep both sides instead:\n\n"
                    f"       {script} {_RESOLVE_CONFLICT_FLAG} {target.display}\n\n"
                    "It writes the union of both sides in time order, each entry once, "
                    "keeping each entry's original time, and stages the file. Advisory "
                    "only: this command was not blocked. Keeping one side is correct "
                    "only when the other side's entries are duplicates or are recorded "
                    "elsewhere."
                ]
            )

        if not target.placed:
            return unknown_verdict_allow(
                "plan_journal_guard",
                "a Bash write whose destination is built at run time, or text the write "
                "analysis could not read, and which could name a plan journal day-file or "
                "`JOURNAL/` directory",
                "Spell the destination out literally, or append journal entries through "
                "`mkplan.bash --journal`, which stamps the real UTC time",
            )

        number = _PLAN_NUMBER_PLACEHOLDER if target.plan_number is None else str(target.plan_number)
        script = target.checkout / plan_dir / MKPLAN_SCRIPT_NAME
        suffix = secrets.token_hex(_BODY_FILE_SUFFIX_BYTES)
        body_file = (
            scratch_root_for(target.checkout)[0]
            / _BODY_FILE_FOLDER
            / f"{int(time.time())}-journal-{number}-{suffix}.md"
        )
        message = self._render(hook_input)
        if target.destructive:
            return GatingResult.deny(
                reason=message + self._destructive_tail(target, plan_dir, number)
            )
        # The target and the command are invocation-specific, so they are shown
        # on every fire, terse or verbose.
        message += (
            f"\n\nTarget: `{target.display}`\n\n"
            "Append the entry through the stamping tool, in two steps:\n\n"
            f"  1. Write the entry BODY with the Write tool to {body_file}\n"
            "     (body only: the tool writes the `## HH:MM · category · REF` heading;\n"
            "     use a fresh file name for every entry).\n"
            "  2. Run:\n\n"
            f'       {script} {_JOURNAL_FLAG} {number} <category> {body_file} --title "short title"\n\n'
            f"     <category> is one of: {', '.join(JOURNAL_CATEGORIES)}. "
            "Add `--ref T1.2` for a task reference.\n\n"
            "It writes the entry as its own file under today's `JOURNAL/YYYY-MM-DD/` folder."
        )
        return GatingResult.deny(reason=message)

    def _destructive_tail(self, target: _JournalTarget, plan_dir: str, number: str) -> str:
        """The invocation-specific half of a deny for removing or rewriting content."""
        script = target.checkout / plan_dir / MKPLAN_SCRIPT_NAME
        return (
            f"\n\nTarget: `{target.display}`\n\n"
            "This edit removes or rewrites existing journal content. A journal is "
            "append-only: no entry is ever changed or taken out, in a day-file or "
            "an entry file.\n\n"
            "- To correct an entry, append a `correction` naming it:\n"
            f'    {script} {_JOURNAL_FLAG} {number} correction <body-file> --ref <HH:MM> --title "short title"\n'
            "- To undo a change already made to this file, restore it exactly:\n"
            f"    git show HEAD:{target.display} > {target.display}\n"
            "  (run from the checkout root; an Edit/Write whose result equals HEAD "
            "is allowed too).\n"
            "- A merge conflict in a day-file: run\n"
            f"    {script} {_RESOLVE_CONFLICT_FLAG} {target.display}\n"
            "  or remove only the conflict-marker lines; dropping one side's "
            "entries is denied."
        )

    def _render(self, hook_input: dict[str, Any]) -> str:
        """Verbose on first fire per transcript, terse after (Plan 00116)."""
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure
        if transcript_path and tracker.was_disclosed(transcript_path, self._rule.rule_id):
            return self._formatter.terse(self._rule)
        if transcript_path:
            tracker.mark_disclosed(transcript_path, self._rule.rule_id)
        return self._formatter.verbose(self._rule)

    def get_claude_md(self) -> str | None:
        return (
            "## plan_journal_guard — journal entries go through `mkplan.bash --journal`\n\n"
            "A plan `JOURNAL/` entry is appended with the stamping tool and nothing "
            "else. It reads the real UTC clock and writes the "
            "`## HH:MM · category · REF` heading itself. Hand-typed stamps have landed "
            "40 minutes in the future, and an append-only journal cannot correct one "
            "until the clock passes it.\n\n"
            "```\n"
            "# 1. Write the entry BODY (no heading) with the Write tool to a FRESH file, e.g.\n"
            f"#    {ProjectPath.SCRATCH_DIR}/ttl-60m/<unix time>-journal-<plan-number>.md\n"
            "# 2. Append it (category: "
            f"{' | '.join(JOURNAL_CATEGORIES)}):\n"
            "CLAUDE/Plan/mkplan.bash --journal <plan-number> <category> "
            f"{ProjectPath.SCRATCH_DIR}/ttl-60m/<unix time>-journal-<plan-number>.md "
            '--title "short title"\n'
            "```\n\n"
            "(Use the project's configured plan directory if it is not `CLAUDE/Plan/`, "
            "and the `mkplan.bash` of the checkout you are in — a worktree has its "
            "own.) The deny message prints the exact command, with absolute paths.\n\n"
            "Each entry is its own file, `JOURNAL/YYYY-MM-DD/HHMMSSZ-<category>-<hex>.md`; "
            "older plans also hold legacy day-files (`NNNNN-Journal-YY-MM-DD.md`) "
            "directly in `JOURNAL/`, which are read but never written again.\n\n"
            "**DENIED**: an `Edit`/`Write` that creates a journal file or changes an "
            "existing one in ANY way (adding, removing, reordering or rewording a line), "
            "and a Bash command that writes into one by any route — `>`, "
            "`>>`, `tee`, a heredoc, `cp`/`mv`/`dd`/`ln`/`rsync`, an in-place editor, "
            "a patch, an interpreter program (inline, on a heredoc, or behind "
            "`timeout`/`uv run`/…). Every "
            "worktree and archived plan included. A destination the shell builds at "
            "run time (`$(date …)`, a variable, a glob, a relative name after `cd`) "
            "that could name a day-file or builds any part after `JOURNAL/`, and text "
            "the write analysis could not read, is ALLOWED with an advisory: the guard "
            "cannot tell where it lands. A command that also writes a literal day-file "
            "is still denied. A wrong entry is fixed by a new "
            "`correction` entry (`--ref HH:MM`), never by editing it.\n\n"
            "**Allowed**: the tool itself, `git` (moving a plan folder into "
            "`Completed/`), a plain `mv SRC DST` of an already-stamped, never-committed "
            "entry file to the same plan-relative path in another checkout (no flags, "
            "no chaining, DST absent), reading a journal, an Edit that removes ONLY conflict-marker "
            "lines, and an exact restore to the committed content — an Edit/Write whose "
            "result equals HEAD, or `git show HEAD:<path> > <path>` from the checkout "
            "root.\n\n"
            "**A merge conflict in a day-file** is resolved with "
            "`CLAUDE/Plan/mkplan.bash --resolve-conflict <day-file>`, which writes the "
            "union of both sides in time order and stages it. No hand edit can resolve "
            "it, and `git checkout --ours/--theirs` on a day-file draws an ADVISORY "
            "(not a deny) naming that command, because it discards the other side's "
            "entries.\n\n"
            "**Active only when** the plan workflow is on, journalling is on with its "
            "directory named `JOURNAL`, and the checkout's plan directory holds "
            "`_JOURNAL_TEMPLATE_.md` and a `mkplan.bash` that offers `--journal`. "
            "Otherwise it is inert, and says so once in the daemon log. Put the "
            "`--journal` pattern into every sub-agent brief that asks for journalling."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for the plan journal guard."""
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            Decision,
            RecommendedModel,
            TestType,
        )

        probe_dayfile = "CLAUDE/Plan/99999-acceptance-probe/JOURNAL/99999-Journal-26-01-01.md"
        probe_body = f"{ProjectPath.ACCEPTANCE_DIR}/journal-99999-acceptance-probe.md"
        return [
            AcceptanceTest(
                title="Block a hand-appended journal entry",
                command=f"echo '## 00:00 · action · —' >> {probe_dayfile}",
                dispatch_as_bash=True,
                description=(
                    "A redirect that appends an entry heading to a plan JOURNAL/ "
                    "day-file is denied, naming `mkplan.bash --journal` with that "
                    "plan's number (Plan 00461)."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", r"mkplan\.bash --journal 99999"],
                safety_notes=(
                    "Denied before execution. The plan number is outside any real "
                    "plan range and the folder does not exist, so even a regressed "
                    "handler lets the shell fail on a missing directory."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Allow appending a journal entry through mkplan.bash --journal",
                command=f"CLAUDE/Plan/mkplan.bash --journal 99999 action {probe_body}",
                dispatch_as_bash=True,
                description=(
                    "The stamping tool is the remedy the deny names, so invoking "
                    "it must never be blocked."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=(
                    "If executed, mkplan.bash validates before it writes: the "
                    "body file does not exist, so it exits with an error and "
                    "writes nothing."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Allow resolving a journal conflict through mkplan.bash --resolve-conflict",
                command=f"CLAUDE/Plan/mkplan.bash --resolve-conflict {probe_dayfile}",
                dispatch_as_bash=True,
                description=(
                    "The conflict-resolving mode is the sanctioned route for a "
                    "merge conflict in a day-file, so invoking it must never be "
                    "blocked (ledger 00474 N345)."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes=(
                    "If executed, mkplan.bash refuses before writing: the "
                    "day-file does not exist, so it exits with an error."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]


def conflict_checkout_paths(command: str) -> list[tuple[str | None, str]]:
    """Every ``(git -C directory, path)`` a ``git checkout/restore --ours/--theirs`` names.

    Reads each simple command of ``command`` (split on ``;``, ``&&``, ``||``,
    ``|``). Text the shell cannot tokenise yields nothing: this feeds an
    advisory, and a command that unreadable is already judged by the
    write analysis.
    """
    lexer = linear_shlex.LinearShlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return []

    found: list[tuple[str | None, str]] = []
    segment: list[str] = []
    for token in tokens:
        if token and set(token) <= _SEGMENT_PUNCTUATION:
            found.extend(_segment_conflict_paths(segment))
            segment = []
        else:
            segment.append(token)
    found.extend(_segment_conflict_paths(segment))
    return found


def _segment_conflict_paths(words: list[str]) -> list[tuple[str | None, str]]:
    """The paths of one simple command, when it is a `--ours/--theirs` git checkout."""
    if not words or words[0] != _GIT:
        return []
    git_dir: str | None = None
    index = 1
    while index < len(words) and words[index].startswith("-"):
        option = words[index]
        takes_value = option in _GIT_GLOBAL_OPTIONS_WITH_VALUE
        if option == _GIT_DIRECTORY_OPTION and index + 1 < len(words):
            git_dir = words[index + 1]
        index += 2 if takes_value else 1
    if index >= len(words) or words[index] not in _GIT_CONFLICT_SUBCOMMANDS:
        return []
    arguments = words[index + 1 :]
    if not any(argument in _CONFLICT_SIDE_FLAGS for argument in arguments):
        return []
    return [(git_dir, argument) for argument in arguments if not argument.startswith("-")]


def _non_blank_lines(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip())


def _needs_expansion(token: str) -> bool:
    return any(character in token for character in _EXPANSION_CHARACTERS)


def _is_anchored(token: str) -> bool:
    """Absolute or home-relative: placed the same wherever the shell stands."""
    return token.startswith((_PATH_SEPARATOR, _HOME_PREFIX))


def _names_journal_dir(text: str) -> bool:
    return DEFAULT_JOURNAL_DIR_NAME in text.split(_PATH_SEPARATOR)


def _could_mention_dayfile(text: str) -> bool:
    """Whether any word of unreadable shell text names a day-file or a
    `JOURNAL/` directory. Quotes are separators here: the text could not be
    tokenised, so a word is judged by what it names, not how it is quoted."""
    for word in _UNREADABLE_WORD_BREAK_RE.split(text):
        if _DAYFILE_MENTION_RE.search(word) or _PLAN_FOLDER_MENTION_RE.search(word):
            return True
        if _names_journal_dir(word):
            return True
    return False


def _is_literal_journal_write(token: str) -> bool:
    """Whether a destination positively lands in a journal despite an unresolved part.

    True when a day-file name is spelled out, or a literal `JOURNAL/` folder
    comes before the first part built at run time. A destination unknown all
    the way through is not one.
    """
    if _DAYFILE_MENTION_RE.search(token):
        return True
    for part in token.split(_PATH_SEPARATOR)[:-1]:
        if _needs_expansion(part):
            return False
        if part == DEFAULT_JOURNAL_DIR_NAME:
            return True
    return False


def _could_name_dayfile(token: str, directories: tuple[str, ...]) -> bool:
    """Whether an unplaceable destination could be a journal day-file.

    Yes when it names one outright, or when its file name is built at run time
    inside a `JOURNAL/` directory: named in the token itself, or entered with
    `cd` before a relative token.
    """
    if _DAYFILE_MENTION_RE.search(token):
        return True
    parts = token.split(_PATH_SEPARATOR)
    if DEFAULT_JOURNAL_DIR_NAME in parts[:-1]:
        # Entry files sit one folder down (Plan 00543), so the folder can be
        # the part built at run time: `JOURNAL/$(date -u +%F)/x.md`.
        after_journal = parts[parts.index(DEFAULT_JOURNAL_DIR_NAME) + 1 :]
        return any(_needs_expansion(part) for part in after_journal)
    if not any(_needs_expansion(part) for part in parts):
        return False
    return not _is_anchored(token) and any(_names_journal_dir(d) for d in directories)
