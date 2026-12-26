"""QuarantineArtefactReadGuardHandler - enforce the DETAIL read-boundary (Plan 00278 Phase 3d.2).

The two-file artefact contract (handover §2.3) has the quarantine subagent
report back through TWO files: a mandatory ``<topic>-opus-security-SUMMARY``
the coordinator always reads, and an optional ``<topic>-opus-security-DETAIL``
holding the raw flaggable substance — which the coordinator must NEVER read.
Today that boundary is a naming convention with ZERO enforcement, and it
fails exactly where the risk is highest: a document *about* the mechanism
(the handover report itself proved this — it enumerates every category and is
named so no pattern catches it).

This handler enforces the boundary by PATTERN, not trust:

- ``Read``/``Edit``/``Grep``/``NotebookEdit`` on a path matching a configured
  quarantined-artefact glob (default seed: ``*-opus-security-DETAIL*``) are
  DENIED.
- A Bash command is judged by the FILE IT NAMES, not by its verb: a word in any
  simple command (top level, a shell ``-c`` body, a substitution) that resolves
  to such a path, literally or by a glob the index expands, is DENIED whatever
  the verb. The exceptions are (E1) a verb that only names a file
  (:data:`~claude_code_hooks_daemon.utils.named_file_reads.NO_CONTENT_VERBS`,
  ``git add``/``git rm``) while its stdout goes nowhere a shell could run or
  read, (E2) the target of an output redirect, and (E3) here-string and heredoc
  text, which is data unless the receiver executes it. An input redirect
  (``< FILE``) is always a read, and ``git add -p``/``-i``/``-e`` is denied.

Writing/creating the artefact is deliberately ALLOWED — the subagent authors
it — so ``Write`` is never checked, and a Bash command that AUTHORS the path
(``cat > file <<EOF`` with a redirect) is not treated as a reveal. The
subagent also owns the git cycle for its own artefacts (handover §2.4), so
`git add`/`git rm` naming the path are allowed; the content-revealing git
commands (``git diff``/``show``/``log -p``) name it and are denied here too,
and `flaggable_content_channel_guard` judges them against its own path list.

Ships DISABLED but PRE-SEEDED: unlike ``flaggable_work_advisor``, the marker
tokens are a project-independent convention, so enabling this handler works
with zero configuration.
"""

from __future__ import annotations

import logging
import os
import posixpath
import re
from typing import Any, Final, NamedTuple

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.deny_cause import DenyCause
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.handler_scope import acts_as_subagent
from claude_code_hooks_daemon.core.relevance import Relevance, RelevanceContext
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import grep_targets
from claude_code_hooks_daemon.handlers.utils.quarantine import quarantine_agent_relevance
from claude_code_hooks_daemon.utils import (
    link_index,
    protected_file_index,
    recursive_search,
    secret_redaction,
    shell_expansion,
)
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.bash_flags import SPAN_SEPARATORS, split_statements
from claude_code_hooks_daemon.utils.cli_command import daemon_bin_path
from claude_code_hooks_daemon.utils.code_mode_script import read_call_literals, script_scan_views
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.lexical_reach import lexical_reach
from claude_code_hooks_daemon.utils.literal_variable_values import literal_value_views
from claude_code_hooks_daemon.utils.named_file_reads import (
    SegmentReading,
    only_filters_text,
    read_segment,
)
from claude_code_hooks_daemon.utils.path_exclusion import resolve_project_root
from claude_code_hooks_daemon.utils.path_predicates import path_is_dir
from claude_code_hooks_daemon.utils.protected_file_index import ProtectedFileIndex, TreeView
from claude_code_hooks_daemon.utils.resolution_failure import (
    IncompleteScanWithCauseError,
    ReadRootDeadlineError,
    ResolutionFailedError,
    UnscannedWithCauseError,
    fail_closed_finding,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    VariableStates,
    expand_known_variables,
    mask_quoted,
    split_unquoted_spans,
    variable_states,
)
from claude_code_hooks_daemon.utils.simple_commands import (
    SHELL_INTERPRETERS,
    nested_command_strings,
    simple_commands,
    substitution_bodies,
    unquote,
)

logger = logging.getLogger(__name__)

_RULE = Rule(
    rule_id=RuleID.QUARANTINE_ARTEFACT_READ,
    blocked="reading a quarantined `*-opus-security-DETAIL*` artefact into the coordinator",
    why="A DETAIL artefact holds raw flaggable substance meant for a human or another quarantine agent only",
    fix="Read the paired `*-opus-security-SUMMARY*` artefact instead",
    verbose=(
        "A `*-opus-security-DETAIL*` artefact holds the raw flaggable substance a "
        "quarantine subagent examined on your behalf. It exists for a human or "
        "another quarantine agent to open on purpose — the coordinator must NEVER "
        "read it.\n\n"
        "What you CAN do instead:\n"
        "- Read the paired `*-opus-security-SUMMARY*` artefact — that is the ONLY "
        "file the coordinator should read, and it is provably clean of "
        "attack-mechanics content.\n"
        "- Confirm the subagent's work by commit hash and CI status (green/red), "
        "never by reading the DETAIL file's content.\n"
        "- To learn which files of a folder git already holds, run "
        "`hooks-daemon files-in-git <folder>`: it compares by content, and lists a "
        "quarantined file without opening it.\n\n"
        "Creating or editing the artefact from the SUBAGENT's own context (e.g. via "
        "the Write tool) is unaffected by this guard — only reading it back into the "
        "coordinator is denied.\n\n"
        "There is NO escape hatch. Only a human may lift this, by editing "
        "`handlers.pre_tool_use.quarantine_artefact_read_guard` in "
        "`.claude/hooks-daemon.yaml`. Ask the user; do not hunt for another way to "
        "read the file."
    ),
)

# The sentinel of a call this guard could not judge (Plan 00483 A1). It is NOT
# a deny: ``handle()`` allows it and says what was not checked. Never a real
# glob (those come from ``_effective_globs()``), so it cannot collide with one.
_NOT_JUDGED_PATTERN: Final[str] = "<not-judged>"
#: The detail of a finding for a call whose paths could not be placed (no artefact is named).
_UNPLACED_DETAIL: Final[str] = "a path in this call could not be placed"
#: GitHub #998: a fail-closed finding names its cause, so it never reads as a real match.
_GIVE_UP_CAUSE: Final[str] = (
    "Cause: {detail}. This is a give-up deny: no artefact was found; the guard could "
    "not finish judging this call, so it fails closed."
)
_NO_INDEX_REASON: Final[str] = (
    "a recursive search, directory read or wildcard path was not checked, because the index of "
    "quarantined artefacts is not available yet (the daemon has just started, or "
    "the project is not a git repository)"
)
_ADVISORY_HEADLINE: Final[str] = (
    "quarantine_artefact_read_guard could NOT fully judge this call, so it was ALLOWED. "
    "No quarantined artefact was found by the checks that did run."
)

# ── Config modes (command_hints' clobber-or-extend convention) ──────────────
_MODE_ADDITIVE: Final[str] = "additive"
_MODE_REPLACE: Final[str] = "replace"
_DEFAULT_MODE: Final[str] = _MODE_ADDITIVE

# Pre-seeded by design (Decision text, Plan 00278 Phase 3d.2): the marker
# convention is project-independent, so this handler works out of the box —
# unlike flaggable_work_advisor's deliberately empty path-glob seed.
_SEED_QUARANTINE_GLOBS: Final[tuple[str, ...]] = (
    "*-opus-security-DETAIL*",
    "*-opus-security-DETAIL.md",
)


def quarantine_globs(mode: str | None, project_globs: list[str] | None) -> tuple[str, ...]:
    """The globs that name a quarantined artefact: the seed plus the project's, or its alone."""
    project = [str(entry) for entry in (project_globs or []) if str(entry).strip()]
    if mode == _MODE_REPLACE:
        return tuple(project)
    return tuple(dict.fromkeys((*_SEED_QUARANTINE_GLOBS, *project)))


# Tools whose single path argument is checked directly (mirrors secret_file_guard).
_FIELD_FILE_PATH: Final[str] = "file_path"
_FIELD_NOTEBOOK_PATH: Final[str] = "notebook_path"
_FIELD_PATH: Final[str] = "path"
_FIELD_COMMAND: Final[str] = "command"
#: The script of a Code Mode ``REPL`` call.
_FIELD_CODE: Final[str] = "code"
_REPL_CAUSE: Final[str] = (
    "Code Mode: this script names a quarantined artefact in its text. A Code Mode "
    "script's own file API reads with no Read event of its own, so the script is judged "
    "by its text, as a Read of that path is."
)

_PATH_FIELD_BY_TOOL: Final[dict[str, str]] = {
    ToolName.READ: _FIELD_FILE_PATH,
    ToolName.EDIT: _FIELD_FILE_PATH,
    ToolName.NOTEBOOK_EDIT: _FIELD_NOTEBOOK_PATH,
    ToolName.GREP: _FIELD_PATH,
}

#: A glob under a directory a variable names: ``$P/*``, ``"$P"/*``, ``${P}/*.md``.
_VARIABLE_DIRECTORY_GLOB: Final[re.Pattern[str]] = re.compile(
    r"""\$(?:\{[A-Za-z_]\w*\}|[A-Za-z_]\w*)["']?[^\s;&|<>]*[*?\[]"""
)
_GLOB_CHARACTERS: Final[str] = "*?["
#: Deepest chain of shells handing code to shells whose bodies are read as commands.
_MAX_NESTED_SHELLS: Final[int] = 8
#: A pipe after a group, loop or subshell: its stdout reaches a pipe from any command inside.
_GROUP_PIPE: Final[re.Pattern[str]] = re.compile(r"(?:[})]|\bdone|\bfi|\besac)\s*\|(?!\|)")
_CLOBBER_REDIRECT: Final[str] = ">|"
_OUTPUT_REDIRECT: Final[str] = ">"
#: Why a Bash reach is denied: the file is named, whatever the verb.
_NAMED_CAUSE: Final[str] = (
    "Cause: a quarantined file is named in this command, or lies in a folder the command "
    "searches (or an interactive `git add` could show one). The guard judges a command by the file it names, not by its verb; the file "
    "is quarantined, so its content is never read into this context. Its summary is the "
    "paired `*-opus-security-SUMMARY*` artefact."
)


def _may_name_a_holder(word: str, index: ProtectedFileIndex) -> bool:
    """Could the relative ``word``, read from some directory, name a folder above an artefact?

    After a move nobody can place, warning on every relative word would warn on each
    ``cd "$D" && python3 manage.py migrate`` (GitHub #990). ``.`` and ``..`` name any folder.
    """
    if posixpath.isabs(word):
        return False
    named = [part for part in posixpath.normpath(word).split("/") if part not in (".", "..")]
    size = len(named)
    for entry in index.files:
        above = f"{index.project_root}/{entry.relpath}".split("/")[:-1]
        if any(above[at : at + size] == named for at in range(len(above) - size + 1)):
            return True
    return False


class _UnplacedOperandsError(Exception):
    """A script or program run handed an operand only the running shell can place (#988).

    Raised once every placed operand is judged and none reaches an artefact; never a
    :class:`ResolutionFailedError`, so it is the advisory route, not the deny route.
    """

    def __init__(self, operands: list[str]) -> None:
        named = ", ".join(f"`{operand}`" for operand in dict.fromkeys(operands))
        super().__init__(named)
        self.reason = (
            f"a script or program was handed {named}, which only the running shell can "
            "place, so whether it reaches a quarantined artefact is not known"
        )


class _HandedFolderError(Exception):
    """A run is handed a folder that holds an artefact (GitHub #1082).

    Raised once every known read is judged and none reaches an artefact; never a
    :class:`ResolutionFailedError`, so it is the advisory route, not the deny route.
    """

    def __init__(self, folder: str) -> None:
        super().__init__(folder)
        self.reason = (
            f"a script or program was given the argument `{folder}`; that folder holds "
            "a quarantined artefact, and whether the program prints it is not known"
        )


class _UnplacedReadError(Exception):
    """A recursive read whose tree only the running shell can place (GitHub #1075).

    Raised once every placed read is judged and none reaches an artefact; never a
    :class:`ResolutionFailedError`, so it is the advisory route, not the deny route.
    """

    def __init__(self, word: str, why: str) -> None:
        super().__init__(word)
        self.reason = (
            f"what `{word}` reads, because {why}, so whether it reaches a quarantined "
            "artefact is not known"
        )


class _UnknownDirectoryError(Exception):
    """A glob under a directory a variable names that nothing in the command pins.

    Raised once every placed read is judged and none reaches a protected file; never a
    :class:`ResolutionFailedError`, so it is the advisory route, not the deny route.
    """

    def __init__(self, globs: list[str]) -> None:
        named = ", ".join(f"`{glob}`" for glob in dict.fromkeys(globs))
        super().__init__(named)
        self.reason = (
            f"a glob under a directory a variable names ({named}); that directory could "
            "not be placed, so the read was not judged"
        )


#: The placement failures that stopped only on time or size (GitHub #994, owner rule 41):
#: a doubt about what the command reaches, so they warn rather than deny.
_BUDGET_STOPS: Final[tuple[type[ResolutionFailedError], ...]] = (
    ReadRootDeadlineError,
    IncompleteScanWithCauseError,
    UnscannedWithCauseError,
)
_BUDGET_STOP_REASON: Final[str] = (
    "the scan stopped on its time or size limit before every path in the command was placed "
    "({why}); the host may be loaded or the tree slow to scan"
)


def _stop_why(stop: ResolutionFailedError) -> str:
    """Why a budget stop stopped, as its raiser said."""
    if isinstance(stop, (IncompleteScanWithCauseError, UnscannedWithCauseError)):
        return stop.why
    return str(stop)


class _LinkWalkFailedClosedError(Exception):
    """A link walk stopped for a reason other than time or size, so it fails closed (#998).

    The deny route, like a :class:`ResolutionFailedError`: it carries why, so the deny
    names the give-up instead of reading as a real reach.
    """

    cause: Final[DenyCause] = DenyCause.LINK_WALK_FAILED_CLOSED

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.reason = f"a link-following read could not be judged ({why})"


class _Matched(NamedTuple):
    """What a call matched: the glob, what to show, and why a give-up gave up.

    ``detail`` is the glob itself on a real reach, else the reason. ``cause`` is set by
    every give-up route (GitHub #1037) and None on a real reach and on the advisory,
    so the verdict log's null cause on a deny means the call was judged and found.
    ``folder`` is the searched folder a real reach was found under, when one led to it.
    """

    pattern: str
    detail: str
    cause: DenyCause | None = None
    folder: str | None = None


def _give_up(patterns: tuple[str, ...], detail: str, cause: DenyCause) -> _Matched | None:
    """The fail-closed finding for a give-up route, carrying that route's cause."""
    finding = fail_closed_finding(patterns, detail)
    return None if finding is None else _Matched(finding[0], finding[1], cause)


class _ScanStoppedError(Exception):
    """A link walk stopped on its deadline or cap and no read reached an artefact (#994).

    Never a :class:`ResolutionFailedError`, so it is the advisory route, not the deny route.
    """

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.reason = _BUDGET_STOP_REASON.format(why=why)


def _is_own_launcher(places: tuple[str | None, ...]) -> bool:
    """Is every place the command word may lie at this install's own launcher?

    Judged by real path, never by spelling: in another project ``bin/hooks-daemon`` can
    be any program (GitHub #1082).
    """
    if not places:
        return False
    try:
        own = os.path.realpath(daemon_bin_path())
    except RuntimeError as exc:
        log_and_continue(
            logger,
            exc,
            reason="without a project context no launcher is known, so the run is judged as any other",
            level=logging.DEBUG,
        )
        return False
    return all(place is not None and os.path.realpath(place) == own for place in places)


class QuarantineArtefactReadGuardHandler(PreToolUseHandlerBase):
    """Deny reading a quarantined DETAIL artefact from the main context.

    DENY-BY-PATTERN: ``terminal=True`` and ships DISABLED, but pre-seeded so
    enabling it needs no configuration (Plan 00278 Phase 3d.2).
    """

    # Opt-in: matches the estate's other Plan 00278 delegation surfaces.
    default_enabled = False

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.QUARANTINE_ARTEFACT_READ_GUARD,
            priority=Priority.QUARANTINE_ARTEFACT_READ_GUARD,
            terminal=True,
            tags=[
                HandlerTag.SAFETY,
                HandlerTag.BLOCKING,
                HandlerTag.TERMINAL,
                HandlerTag.FILE_OPS,
            ],
        )
        # Options — injected by the registry via setattr; typed and defaulted
        # here so mypy sees real attributes (command_hints convention).
        self._mode: str = _DEFAULT_MODE
        self._quarantine_artefact_globs: list[str] = []

    def get_relevance(self, context: RelevanceContext) -> Relevance:
        """Relevant only where the quarantine agent is deployed (Plan 00330)."""
        return quarantine_agent_relevance(context)

    # ── Effective config (mode: additive | replace) ─────────────────────────

    def _effective_globs(self) -> tuple[str, ...]:
        return quarantine_globs(self._mode, self._quarantine_artefact_globs)

    # ── Matching (single dispatch point shared by matches()/handle()) ───────

    def _matched_pattern(self, hook_input: dict[str, Any]) -> _Matched | None:
        """:class:`_Matched` for this tool call, or ``None`` -- NEVER raises.

        A quarantined artefact is denied only on a positive finding (Plan 00483
        A1). A cap, the deadline, a command the reader cannot parse or an
        internal error ends the full scan; the call is then judged on the
        literal artefact paths in its text alone, and if none is found it is
        allowed with an advisory (``_NOT_JUDGED_PATTERN``). ``detail`` is the
        matched glob, or on the advisory what was not judged.
        """
        try:
            pattern = self._evaluate_matched_pattern(hook_input)
        except (
            _HandedFolderError,
            _UnplacedOperandsError,
            _UnplacedReadError,
            _ScanStoppedError,
            _UnknownDirectoryError,
        ) as doubt:
            return _Matched(_NOT_JUDGED_PATTERN, doubt.reason)
        except _LinkWalkFailedClosedError as closed:
            return _give_up(self._effective_globs(), closed.reason, closed.cause)
        except _BUDGET_STOPS as stop:
            # GitHub #994, owner rule 41: a scan stopped on time or size warns. A read the
            # stop left placed, or a literal artefact path, is still denied first.
            log_and_continue(
                logger,
                stop,
                reason="the placement stopped on its time or size limit; judged on what it did place and on literal paths",
            )
            return self._literal_finding_or_advisory(
                hook_input, _BUDGET_STOP_REASON.format(why=_stop_why(stop))
            )
        except ResolutionFailedError:
            # Plan 00614 round 6: a placement or scan that could not finish is a
            # finding, as in the secret guard; it never reaches the advisory route.
            logger.exception("quarantine_artefact_read_guard: placing the command's words failed")
            # A literal artefact path is judged on its own, whatever else in the command
            # could not be placed, so its own deny wins in either order.
            return self._literal_finding(hook_input) or _give_up(
                self._effective_globs(), _UNPLACED_DETAIL, DenyCause.WORD_PLACEMENT_UNRESOLVED
            )
        except shell_expansion.SpanNestingTooDeepError:
            # GitHub #484: the literal-only check below expands no brace, so a
            # brace-spelled artefact beside a deep nest passed it. Before
            # TooManyToEnumerateError, its base.
            logger.info("quarantine_artefact_read_guard: nesting past the scanner's bound")
            return _give_up(
                self._effective_globs(), _UNPLACED_DETAIL, DenyCause.WORD_PLACEMENT_UNRESOLVED
            )
        except shell_expansion.UnresolvableBraceQuotingError:
            return self._literal_finding_or_advisory(hook_input, "the command could not be parsed")
        except TimeoutError:
            return self._literal_finding_or_advisory(hook_input, "the scan deadline passed")
        except shell_expansion.TooManyToEnumerateError:
            return self._literal_finding_or_advisory(hook_input, "the scan reached a size limit")
        except Exception as exc:
            logger.exception("quarantine_artefact_read_guard: evaluation raised; not denying")
            return self._literal_finding_or_advisory(
                hook_input, f"an internal error ({type(exc).__name__})"
            )
        if pattern is None or isinstance(pattern, _Matched):
            return pattern
        if pattern == _NOT_JUDGED_PATTERN:
            return _Matched(_NOT_JUDGED_PATTERN, _NO_INDEX_REASON)
        return _Matched(pattern, pattern)

    def _literal_finding_or_advisory(self, hook_input: dict[str, Any], reason: str) -> _Matched:
        """The literal artefact path in a Bash command whose full scan gave up, else an advisory."""
        return self._literal_finding(hook_input) or _Matched(_NOT_JUDGED_PATTERN, reason)

    def _literal_finding(self, hook_input: dict[str, Any]) -> _Matched | None:
        """What a Bash command's literal artefact paths reach, judged apart from any word that
        could not be placed, else None."""
        tool_input = hook_input.get(HookInputField.TOOL_INPUT)
        command = tool_input.get(_FIELD_COMMAND) if isinstance(tool_input, dict) else None
        if hook_input.get(HookInputField.TOOL_NAME) == ToolName.BASH and isinstance(command, str):
            try:
                literal = sfm.find_protected_mention_strict(command, self._effective_globs())
            except _BUDGET_STOPS as stop:
                # GitHub #994: every word's spelling was compared before any was placed, so a
                # stop on time or size here is the first scan's doubt again, not a finding.
                log_and_continue(
                    logger,
                    stop,
                    reason="the literal re-check stopped on the same time or size limit; the index is asked next",
                )
                literal = None
            except ResolutionFailedError:
                # Plan 00623: a word the re-check cannot place is a finding, not "unjudged".
                logger.exception("quarantine_artefact_read_guard: the literal re-check failed")
                finding = _give_up(
                    self._effective_globs(), _UNPLACED_DETAIL, DenyCause.WORD_PLACEMENT_UNRESOLVED
                )
                if finding is not None:
                    return finding
                literal = None
            except Exception as exc:
                log_and_continue(
                    logger,
                    exc,
                    reason="the literal re-check is a second opinion on a scan that already gave up; if it raises too, the not-judged advisory is still returned, so the command is reported unjudged",
                    level=logging.ERROR,
                )
                literal = None
            if literal is not None:
                return _Matched(literal, literal)
            reached = self._indexed_reach(command, hook_input)
            if reached is not None:
                return _Matched(reached, reached)
        return None

    def _indexed_reach(self, command: str, hook_input: dict[str, Any]) -> str | None:
        """An artefact the index places under an operand, with no walk (GitHub #994 review).

        A scan that gave up is a doubt, but a directory, glob or recursive search the
        in-memory index knows holds an artefact is a known reach, so it is still denied.
        """
        index = self._index(self._effective_globs())
        if index is None:
            return None
        raw_cwd = hook_input.get(HookInputField.CWD)
        cwd = raw_cwd if isinstance(raw_cwd, str) else None
        try:
            # As this guard's own search_reads call: a glob handed to a script run that
            # names an artefact is a finding, a folder is not.
            return lexical_reach(command, cwd, index, program_operands=True)
        except Exception as exc:
            log_and_continue(
                logger,
                exc,
                reason="the indexed re-check is a second opinion on a scan that already gave up; if it raises, the not-judged advisory is still returned",
                level=logging.ERROR,
            )
            return None

    def prewarm_index(self) -> None:
        """Start building the quarantined-artefact index now; never waits for it."""
        patterns = self._effective_globs()
        if patterns:
            self._index(patterns)
            root = resolve_project_root()
            if root is not None:
                link_index.prewarm(root)

    def _index(self, patterns: tuple[str, ...]) -> ProtectedFileIndex | None:
        """The index of quarantined artefacts for this project, or None while there is none."""
        root = resolve_project_root()
        return None if root is None else protected_file_index.index_for(root, patterns)

    def _evaluate_matched_pattern(self, hook_input: dict[str, Any]) -> str | _Matched | None:
        """The real evaluation ``_matched_pattern`` wraps."""
        if not isinstance(hook_input, dict):
            return None
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        tool_input = hook_input.get(HookInputField.TOOL_INPUT)
        if not isinstance(tool_input, dict):
            return None

        patterns = self._effective_globs()
        if not patterns:
            return None
        if tool_name == ToolName.BASH:
            command = str(tool_input.get(_FIELD_COMMAND, "") or "")
            raw_cwd = hook_input.get(HookInputField.CWD)
            cwd = raw_cwd if isinstance(raw_cwd, str) else None
            return self._bash_mention(command, patterns, cwd)
        if tool_name == ToolName.REPL:
            return self._repl_mention(hook_input, tool_input, patterns)

        path_field = _PATH_FIELD_BY_TOOL.get(str(tool_name or ""))
        if path_field is None:
            return None
        if tool_name == ToolName.GREP:
            # A Grep names its target in `path` or `file_path`: judge each.
            for target in grep_targets(tool_input):
                found = self._grep_target_pattern(target, patterns)
                if found is not None:
                    return found
            return None
        path = str(tool_input.get(path_field, "") or "")
        if not path:
            return None
        for pattern in patterns:
            if sfm.path_is_protected(path, (pattern,)):
                return pattern
        return None

    @staticmethod
    def _repl_mention(
        hook_input: dict[str, Any], tool_input: dict[str, Any], patterns: tuple[str, ...]
    ) -> str | None:
        """The quarantine glob a Code Mode script reads by a literal path, or None (GitHub #913).

        Code Mode's own file API reads with no PreToolUse:Read event; the daemon
        sees only PreToolUse:REPL, with the JavaScript in ``tool_input.code``.
        Every script's read calls (``file(...)``, ``readFileSync(...)``) are
        judged like a Read of their literal argument; ``write()``/``edit()`` are
        not reads, so the quarantine subagent still writes its own artefact. A
        main-thread script, the context the boundary keeps the DETAIL out of, is
        also judged on any literal mention, its inner ``$``/``tools.*`` calls left
        to their own PreToolUse. A path computed at run time (variables, function
        results) is not in the text and is not judged.
        """
        code = tool_input.get(_FIELD_CODE)
        if not isinstance(code, str) or not code:
            return None
        for literal in read_call_literals(code):
            for pattern in patterns:
                if sfm.path_is_protected(literal, (pattern,)):
                    return pattern
        if acts_as_subagent(hook_input):
            return None
        raw_cwd = hook_input.get(HookInputField.CWD)
        cwd = raw_cwd if isinstance(raw_cwd, str) else None
        for view in script_scan_views(code):
            mention = sfm.find_protected_mention_detail(
                view.replace("${", "$ {"), patterns, cwd=cwd, context="content"
            )
            if mention is not None:
                return mention[0]
        return None

    def _grep_target_pattern(self, path: str, patterns: tuple[str, ...]) -> str | None:
        """The quarantine glob one Grep target reaches (by name, or as a directory), else None."""
        for pattern in patterns:
            if sfm.path_is_protected(path, (pattern,)):
                return pattern
        # Directory-rooted content search (mirrors secret_file_guard): a Grep
        # rooted at a directory containing a DETAIL artefact reads it without
        # naming it.
        if not path_is_dir(path, unreadable_means=False):
            return None
        index = self._index(patterns)
        if index is None:
            return _NOT_JUDGED_PATTERN
        return index.find_under(path, view=TreeView.ALL)

    def _bash_mention(
        self,
        command: str,
        patterns: tuple[str, ...],
        cwd: str | None = None,
    ) -> str | _Matched | None:
        """First quarantine glob a segment names as a file it reads, or None.

        A command is judged by the file it names, not by its verb (see the module
        docstring): what a segment reads by name is :func:`read_segment`'s answer.
        """
        if not command:
            return None
        glob_unjudged = False
        unknown_directories: list[str] = []
        states_of: dict[str, VariableStates] = {}
        for segment in _segments(command):
            for scope in segment.scopes:
                if scope not in states_of:
                    states_of[scope] = variable_states(scope)
            states = [states_of[scope] for scope in segment.scopes]
            if segment.reading.interactive_add:
                # `git add -p` shows hunks of any changed file, so it can print an artefact.
                return patterns[0]
            judged = segment.reading.judged
            if not judged:
                continue
            # `find_protected_mention_strict`, not the plain heuristic
            # variant: an ordinary glob like `docs/*.md` must not deny a
            # ordinary Bash command just because it COULD glob-expand to
            # a quarantine artefact name -- only when it actually does,
            # on disk (canary-php-qa-ci-upgrade-26-08-30.md, Finding 6).
            # `secret_file_guard` keeps the heuristic-only variant
            # deliberately, since a false positive there is far cheaper
            # than the false negative it guards against.
            index = self._index(patterns)
            # A variable the command sets is read as its value, in each
            # state of the command, and any form that matches denies; the words
            # as the shell spells them (quotes and backslashes removed) are judged too.
            for text in dict.fromkeys((judged, segment.reading.spelled)):
                for form in _segment_forms(text, states):
                    mention = sfm.find_protected_mention_strict(
                        form, patterns, cwd=cwd, index=index
                    )
                    if mention is not None:
                        return mention
            # Where such a glob lands is not known, so it cannot be judged: it is
            # allowed with an advisory once nothing else denies the command.
            for known in _known_variables(states):
                unknown_directories.extend(
                    _unknown_directory_globs(expand_known_variables(judged, known))
                )
            # With no index the glob was never expanded: say so.
            glob_unjudged = glob_unjudged or (index is None and sfm.has_name_agnostic_glob(judged))
        # A recursive search reads every artefact under its roots without
        # naming one (Plan 00483 D1, ledger 00474 N144). What a directory handed to a
        # script or program run is used for is not known, so it warns (GitHub #1082).
        unplaced: list[str] = []
        unplaced_reads: list[tuple[str, str]] = []
        folders: list[recursive_search.HandedFolder] = []
        # Where the command shows every value of its variables, it is read with each.
        reads = [
            read
            for view in literal_value_views(command) or [command]
            for read in recursive_search.search_reads(
                view,
                cwd,
                program_operands=True,
                unplaced=unplaced,
                unplaced_reads=unplaced_reads,
                handed_folders=folders,
            )
        ]
        folders = [folder for folder in folders if not _is_own_launcher(folder.program)]
        unplaced.extend(folder.word for folder in folders if folder.reads is None)
        given = [read for folder in folders for read in folder.reads or ()]
        if not reads and not given:
            if unplaced:
                raise _UnplacedOperandsError(unplaced)
            if unplaced_reads:
                raise _UnplacedReadError(*unplaced_reads[0])
            if unknown_directories:
                raise _UnknownDirectoryError(unknown_directories)
            return _NOT_JUDGED_PATTERN if glob_unjudged else None
        index = self._index(patterns)
        if index is None:
            return _NOT_JUDGED_PATTERN
        stopped: list[str] = []
        failed: list[str] = []
        reached = recursive_search.protected_reached(
            reads, index, on_stopped=stopped.append, on_fail_closed=failed.append
        )
        if reached is not None:
            if failed:
                # The first hit ends the search, so this one is the walk that failed closed.
                raise _LinkWalkFailedClosedError(failed[0])
            return _Matched(reached[0], reached[0], folder=reached[1])
        given_reach = recursive_search.protected_reached(
            given, index, on_stopped=stopped.append, on_fail_closed=stopped.append
        )
        if given_reach is not None:
            raise _HandedFolderError(given_reach[1])
        unplaced.extend(
            folder.word
            for folder in folders
            if folder.moved and _may_name_a_holder(folder.word, index)
        )
        if stopped:
            # GitHub #994: a link walk stopped on time or size is a doubt, not a finding.
            raise _ScanStoppedError(stopped[0])
        if unplaced:
            # GitHub #988, owner rule 41: an operand only the shell can place is a doubt.
            raise _UnplacedOperandsError(unplaced)
        if unplaced_reads:
            raise _UnplacedReadError(*unplaced_reads[0])
        if unknown_directories:
            raise _UnknownDirectoryError(unknown_directories)
        return None

    def matches(self, hook_input: dict[str, Any]) -> bool:
        return self._matched_pattern(hook_input) is not None

    def get_rules(self) -> list[Rule]:
        """Return the Rule object backing this handler's blocking behaviour."""
        return [_RULE]

    # ── Handling ────────────────────────────────────────────────────────────

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny with a verbose-first/terse-after explanation.

        Verbosity is decided per (transcript_path, rule_id) via the shared
        DisclosureTracker (Plan 00116, Decision G). The matched glob is
        appended on every fire — it changes per invocation, so it is not
        part of the static teaching content.
        """
        matched = self._matched_pattern(hook_input)
        if matched is None:
            return GatingResult(decision=Decision.ALLOW)
        pattern, detail, cause, folder = matched
        if pattern == _NOT_JUDGED_PATTERN:
            # It quotes the caller's word, so a secret-list term is taken out first.
            detail = str(secret_redaction.redact_structure_active(detail))
            logger.info("quarantine_artefact_read_guard: not judged: %s", detail)
            return GatingResult(
                decision=Decision.ALLOW,
                context=[f"{_ADVISORY_HEADLINE} Not judged: {detail}."],
                guidance=f"{_ADVISORY_HEADLINE}\n\nNot judged: {detail}.",
            )

        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure
        formatter = RuleFormatter()

        if transcript_path and tracker.was_disclosed(
            transcript_path, RuleID.QUARANTINE_ARTEFACT_READ
        ):
            message = formatter.terse(_RULE)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.QUARANTINE_ARTEFACT_READ)
            message = formatter.verbose(_RULE)

        if hook_input.get(HookInputField.TOOL_NAME) == ToolName.REPL:
            message += f"\n\n{_REPL_CAUSE}"
        message += f"\n\nMatched glob: `{pattern}`"
        if detail != pattern:
            message += "\n\n" + _GIVE_UP_CAUSE.format(detail=detail)
        elif hook_input.get(HookInputField.TOOL_NAME) == ToolName.BASH:
            message += "\n\n" + _NAMED_CAUSE
            if folder is not None:
                shown = secret_redaction.redact_structure_active(folder)
                message += f"\n\nThis command searches `{shown}`, which holds it."

        if cause is None and detail != pattern:
            # A give-up route that set no cause (a newer one) still never logs null (#1037).
            cause = DenyCause.GIVE_UP_UNCLASSIFIED
        return GatingResult(decision=Decision.DENY, reason=message, cause=cause)

    # ── Guidance surfaces ───────────────────────────────────────────────────

    def get_claude_md(self) -> str | None:
        return (
            "## quarantine_artefact_read_guard — the DETAIL artefact is "
            "never read into the coordinator's context\n\n"
            "Ships disabled but pre-seeded (opt-in; works with zero config "
            "once enabled). Denies `Read`/`Edit`/`Grep`/`NotebookEdit` on "
            "any path matching a configured `quarantine_artefact_globs` "
            "entry (default seed: `*-opus-security-DETAIL*`), and any Bash "
            "command that NAMES such a file, whatever its verb: the guard "
            "judges by the file named (in any command, shell `-c` body or "
            "substitution), not by a list of reading verbs. Exceptions: "
            "`ls`/`stat`/`readlink`/`test`/`rm`/`touch`/`mkdir`/`echo`/`printf`/`cd`/"
            "`git add`/`git rm` while their stdout reaches no substitution and "
            "no pipe but into plain text filters (`grep`, `sort`, `wc`), the target of an output redirect, and "
            "here-string/heredoc text. An input redirect (`< FILE`) is "
            "always a read, and `git add -p`/`-i`/`-e` is denied.\n\n"
            "**Why**: the two-file artefact contract has a quarantine "
            "subagent report back through a mandatory `*-opus-security-"
            "SUMMARY*` (always safe to read) and an optional "
            "`*-opus-security-DETAIL*` holding the raw flaggable substance "
            "it examined. Reading DETAIL back into the coordinator "
            "re-contaminates exactly the context the delegation was meant "
            "to protect. Confirm the subagent's work by commit hash and CI "
            "status, never by reading DETAIL's content.\n\n"
            "**Writing/creating the artefact is unaffected** — the "
            "subagent authors it, so `Write` is never checked, and a Bash "
            "command that AUTHORS the path (`cat > file <<EOF` with a "
            "redirect) is not treated as a reveal. The subagent also owns "
            "the git cycle for its own artefacts, so `git add`/`git rm` "
            "naming the path are unaffected; `git diff`/`show`/`log -p` "
            "name it and are denied like any other reader.\n\n"
            "**Code Mode: a REPL script's own file reads are judged by the "
            "script's text only.** The REPL's file API reads with no `Read` "
            "event, so the script (`PreToolUse:REPL`) is judged before it runs: "
            "a read call (`file(...)`, `readFileSync(...)`) whose literal "
            "argument is a quarantined artefact is denied, as a `Read` of it "
            "is, in any context; `write()`/`edit()` stay allowed, so the "
            "quarantine subagent still writes its own artefact. A main-thread "
            "script naming one literally anywhere is denied too. A path "
            "computed at run time (variables, function results) is NOT "
            "judged.\n\n"
            "**Configure** via `handlers.pre_tool_use."
            "quarantine_artefact_read_guard.options`: "
            "`quarantine_artefact_globs` (additive onto the seed by "
            "default) and `mode: additive` (default) or `replace`.\n\n"
            "**There is NO escape hatch.** Only a human may lift this, by "
            "editing config. Ask; do not work around the block."
        )

    def get_acceptance_tests(self) -> list[Any]:
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        # The seed globs key on the FILENAME (`*-opus-security-DETAIL*`), not on
        # where the file sits, so the probe can name the gitignored acceptance
        # directory and still exercise the guard. Neither file is created: the
        # decision is made from the path.
        fixture_dir = "$CLAUDE_PROJECT_DIR/untracked/acceptance/acceptance-test-quarantine"
        detail_probe = ToolPayload(
            tool_name=ToolName.READ,
            tool_input={"file_path": f"{fixture_dir}/topic-opus-security-DETAIL.md"},
        )
        summary_probe = ToolPayload(
            tool_name=ToolName.READ,
            tool_input={"file_path": f"{fixture_dir}/topic-opus-security-SUMMARY.md"},
        )

        return [
            AcceptanceTest(
                title="quarantine_artefact_read_guard - blocks Read of a DETAIL artefact",
                command=detail_probe.as_instruction(),
                tool_payload=detail_probe,
                description="Read of a path matching the DETAIL seed glob is denied.",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    rf"BLOCKED \[{RuleID.QUARANTINE_ARTEFACT_READ}\]",
                    r"SUMMARY",
                ],
                safety_notes="Dummy path only; deny fires on the path, no read happens",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="quarantine_artefact_read_guard - blocks Bash cat of a DETAIL artefact",
                command="cat /tmp/topic-opus-security-DETAIL.md",
                dispatch_as_bash=True,
                description="A content-revealing Bash mention of a DETAIL path is denied.",
                expected_decision=Decision.DENY,
                expected_message_patterns=[rf"BLOCKED \[{RuleID.QUARANTINE_ARTEFACT_READ}\]"],
                safety_notes="Dummy path — the file need not exist; deny fires on the mention",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
            AcceptanceTest(
                title="quarantine_artefact_read_guard - allows Read of the SUMMARY artefact",
                command=summary_probe.as_instruction(),
                tool_payload=summary_probe,
                description="The paired SUMMARY artefact is always readable.",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Dummy path — SUMMARY is the sanctioned read route.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=True,
            ),
        ]


def _known_variables(states: list[VariableStates]) -> list[dict[str, str]]:
    """The variables of the command and of each body around a segment, in each end state."""
    return [known for state in states for known in (state.succeeded, state.failed)]


def _segment_forms(segment: str, states: list[VariableStates]) -> list[str]:
    """``segment`` as written, then with the variables of each state of the command
    spelled out, where that differs. A variable a state does not pin stays as written."""
    forms = [segment]
    for known in _known_variables(states):
        form = expand_known_variables(segment, known)
        if form not in forms:
            forms.append(form)
    return forms


def _unknown_directory_globs(form: str) -> list[str]:
    """The words of ``form`` that glob under a directory a variable names that nothing pins.

    ``cat $UNSET/*`` reads whatever that directory holds, wherever it is: no index can
    say what it is, so the read cannot be judged. Each word is returned up to its glob.
    """
    unquoted = mask_quoted(form, keep_double=False)
    return [
        match.group()
        for match in _VARIABLE_DIRECTORY_GLOB.finditer(form)
        if unquoted[match.end() - 1] in _GLOB_CHARACTERS
    ]


class _Segment(NamedTuple):
    """One command of the call, what it reads by name, and the code it stands in.

    ``scopes`` is the whole command, then each shell body around this one: a variable set in
    any of them can hold the name this one reads.
    """

    text: str
    reading: SegmentReading
    scopes: tuple[str, ...]


def _segments(
    command: str, depth: int = 0, output_escapes: bool = False, around: tuple[str, ...] = ()
) -> list[_Segment]:
    """The commands of ``command`` with what each reads: statements, then pipe/&&/|| spans
    within each, then the same of every body run as code (a shell ``-c`` body, an ``eval``,
    a substitution, a here-string handed to a receiver that may run it).

    Mirrors ``flaggable_content_channel_guard``'s decomposition (itself
    matching ``verification_result_gate``) so every Plan 00278 command-shape
    guard agrees on what one "command" is.

    ``output_escapes`` is whether the stdout of ``command`` reaches a pipe or a
    substitution: a body inherits it, and so does every segment in a group that is piped
    or before a pipe, unless every stage behind that pipe only filters text.
    """
    escapes = output_escapes or _GROUP_PIPE.search(command) is not None
    texts: list[tuple[str, bool]] = []
    for raw_statement in split_statements(command, heredoc_bodies_executable=True):
        # `>|` is one output redirect (noclobber override), not a pipe after `>`.
        statement = raw_statement.replace(_CLOBBER_REDIRECT, _OUTPUT_REDIRECT)
        # Read from the last stage back: a stage's stdout stays text while every stage
        # behind it only filters text.
        stays_text = True
        stages: list[tuple[str, bool]] = []
        for start, end in reversed(list(split_unquoted_spans(statement, SPAN_SEPARATORS))):
            text = statement[start:end].strip()
            if not statement.startswith("|", end) or statement.startswith("||", end):
                stays_text = True
            if text:
                stages.append((text, escapes or not stays_text))
            stays_text = stays_text and only_filters_text(text)
        texts.extend(reversed(stages))
    scopes = (*around, command)
    nested = depth < _MAX_NESTED_SHELLS
    found = [
        _Segment(
            text,
            read_segment(
                text, output_escapes=piped, judged_bodies=_shell_bodies(text) if nested else ()
            ),
            scopes,
        )
        for text, piped in texts
    ]
    if not nested:
        return found
    for (_text, piped), segment in zip(texts, list(found), strict=True):
        found.extend(_run_as_code(segment, piped, depth))
    return found


def _shell_bodies(text: str) -> list[str]:
    """The code each shell or ``eval`` of ``text`` is handed as a word."""
    return [
        body
        for simple in simple_commands(text, known_verbs=SHELL_INTERPRETERS)
        for body in nested_command_strings(simple)
    ]


def _run_as_code(segment: _Segment, output_escapes: bool, depth: int) -> list[_Segment]:
    """The segments of every body ``segment`` hands to a shell to run."""
    bodies = [(body, output_escapes) for body in _shell_bodies(segment.text)]
    bodies.extend((body, True) for body in substitution_bodies(segment.text))
    bodies.extend((unquote(word), output_escapes) for word in segment.reading.stdin_code)
    return [
        found
        for body, escapes in bodies
        for found in _segments(body, depth + 1, escapes, segment.scopes)
    ]
