"""FlaggableContentChannelGuardHandler - deny content-revealing git/grep (Plan 00278 Phase 3d.1).

The ``flaggable_work_advisor`` (Phase 3) can only ADVISE that a Read/Edit/
Write/Grep or a Bash mention of a flaggable path should be delegated before
opening the content. It cannot close one specific leak the field report
identified by inspection rather than by an actual flip: ``git diff``,
``git show``, ``git log -p``, ``git add -p``, and the ``grep``/``rg`` family
pull a flaggable file's content into the coordinator's context INSIDE a
routine command's output, with no deliberate ``Read`` at all — a file-handoff
contract does not cover this, because nobody ever decided to read the file.

This handler DENIES that shape deterministically: a Bash command segment
whose SHAPE is content-revealing (a small named constant tuple, extendable
via config) AND that references a configured flaggable path glob. A plain
``git status``, ``git log`` (no ``-p``), or ``git add <path>`` (no ``-p``) is
NOT content-revealing and is never touched — this is a command-SHAPE guard,
not a blanket ban on mentioning a flaggable path in Bash (that is
``flaggable_content_channel_guard``'s narrower, explicit scope; a bare mention
with no revealing shape is left to ``flaggable_work_advisor``'s advisory).

Ships DISABLED: the flaggable boundary is project-specific, matching
``flaggable_work_advisor``. Once enabled, this handler DENIES with no escape
hatch — an agent that could type its own justification would have
self-authorised exactly the disclosure this guard exists to prevent (the
``secret_file_guard`` doctrine).
"""

from __future__ import annotations

import fnmatch
import logging
import posixpath
import re
import shlex
from dataclasses import dataclass
from typing import Any, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.deny_cause import DenyCause
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.constants.tools import ToolName
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.relevance import Relevance, RelevanceContext
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command, grep_targets
from claude_code_hooks_daemon.handlers.utils.quarantine import quarantine_agent_relevance
from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils import secret_file_matching as sfm
from claude_code_hooks_daemon.utils.command_evasion import GIT_INVOCATION
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.path_exclusion import resolve_project_root
from claude_code_hooks_daemon.utils.recursive_search import (
    TOOL_GIT,
    TOOL_GREP,
    TOOL_RG,
    SearchArguments,
    command_segments,
    expand_tilde,
    git_overrides_worktree,
    git_placement,
    scan_options,
    search_command,
    shell_directory_after,
    unknown_tilde,
)
from claude_code_hooks_daemon.utils.resolution_failure import (
    ResolutionFailedError,
    fail_closed_finding,
)
from claude_code_hooks_daemon.utils.shell_segmentation import shell_word_spans
from claude_code_hooks_daemon.utils.unknown_verdict import unknown_verdict_allow

_RULE = Rule(
    rule_id=RuleID.FLAGGABLE_CONTENT_CHANNEL,
    blocked="a content-revealing git/grep command shape over a flaggable path",
    why="It would reveal flaggable content inside routine command output, with no deliberate Read at all",
    fix="Delegate the WHOLE review to the quarantine subagent instead",
    verbose=(
        "Reading or producing attack-mechanics content in THIS context can "
        "silently downgrade the session's model. Delegate the WHOLE review of "
        "this file to the quarantine subagent instead:\n"
        '  Agent(subagent_type: "hooks-daemon-opus-security", '
        "prompt: <goal + files, not a narration>)\n\n"
        "The quarantine subagent owns the entire git cycle for flaggable files "
        "— it stages, commits and pushes them itself. Confirm CI by status "
        "(green/red), never by diffing the content yourself.\n\n"
        "There is NO escape hatch. Only a human may lift this, by editing "
        "`handlers.pre_tool_use.flaggable_content_channel_guard` in "
        "`.claude/hooks-daemon.yaml`. Ask the user; do not hunt for another way "
        "to reveal the content."
    ),
)

# ── Config modes (command_hints' clobber-or-extend convention) ──────────────
_MODE_ADDITIVE: Final[str] = "additive"
_MODE_REPLACE: Final[str] = "replace"
_DEFAULT_MODE: Final[str] = _MODE_ADDITIVE

# The flaggable-path seed is deliberately empty -- like flaggable_work_advisor,
# the boundary is project-specific and this handler is inert until configured.
_SEED_PATH_GLOBS: Final[tuple[str, ...]] = ()

# Content-revealing command SHAPES (handover §1.3/§3.3): each pair is a
# human-readable label (echoed in the deny reason) and a regex matched
# against a single command SEGMENT (one statement/span, already split on
# ``;``/``&&``/``||``/``|``/newline). ``git status``, a plain ``git log``, and
# a plain ``git add <path>`` are deliberately absent -- they do not reveal
# content and must stay allowed even when they name a flaggable path.
#
# ``GIT_INVOCATION`` (shared with destructive_git.py) folds in git's own
# global options (``git -C <path> diff``) between the binary and the
# subcommand, and its ``\b`` anchor already tolerates a path-qualified or
# env-prefixed binary (``/usr/bin/git``, ``env git``) for free -- the same
# un-bypassable shape every other command-anchored handler in this codebase
# uses. The grep family has no equivalent "options between name and itself"
# problem, so a bare ``\b`` anchor (no ``^``) is enough for the same reason.
_CONTENT_REVEALING_PATTERNS: Final[tuple[tuple[str, str], ...]] = (
    ("git diff", rf"{GIT_INVOCATION}diff\b"),
    ("git show", rf"{GIT_INVOCATION}show\b"),
    ("git log -p", rf"{GIT_INVOCATION}log\b.*(?:\s-p\b|\s--patch\b)"),
    ("git add -p", rf"{GIT_INVOCATION}add\b.*(?:\s-p\b|\s--patch\b)"),
    ("grep/rg content search", r"\b(?:grep|egrep|fgrep|rg)\b"),
)

logger = logging.getLogger(__name__)

# Label attached to a project-supplied ``extra_content_revealing_patterns``
# entry in the deny reason -- these are raw regexes, not named shapes.
_CUSTOM_SHAPE_LABEL: Final[str] = "custom content-revealing pattern"

# Process-lifetime cache, keyed by source string (sensitive_content.py's
# ``compiled_public_pattern`` precedent).
_COMPILED_SHAPE_CACHE: dict[str, re.Pattern[str] | None] = {}


def _compiled_shape_pattern(pattern: str) -> re.Pattern[str] | None:
    """Compile ``pattern`` (case-insensitive), caching by source string.

    A pattern that fails to compile is a documented no-match (never crashes
    the handler) — cached as ``None`` so a broken client config is not
    re-attempted on every event, and logged at WARNING once, when it is
    cached, because the guard is then narrower than its config says.
    """
    if pattern in _COMPILED_SHAPE_CACHE:
        return _COMPILED_SHAPE_CACHE[pattern]
    try:
        compiled: re.Pattern[str] | None = re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        log_and_continue(
            logger,
            exc,
            reason=(
                f"configured pattern {pattern!r} does not compile and will never match; it is "
                "dropped, the other patterns still guard, and this warning names it"
            ),
        )
        compiled = None
    _COMPILED_SHAPE_CACHE[pattern] = compiled
    return compiled


class FlaggableContentChannelGuardHandler(PreToolUseHandlerBase):
    """Deny content-revealing git/grep commands over configured flaggable paths.

    DENY-BY-SHAPE: ``terminal=True`` and ships DISABLED — a project opts in by
    configuring ``flaggable_path_globs`` (Plan 00278 Phase 3d.1).
    """

    # Opt-in: the flaggable boundary is project-specific (Plan 00278).
    default_enabled = False

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.FLAGGABLE_CONTENT_CHANNEL_GUARD,
            priority=Priority.FLAGGABLE_CONTENT_CHANNEL_GUARD,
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
        self._flaggable_path_globs: list[str] = []
        self._extra_content_revealing_patterns: list[str] = []

    def get_relevance(self, context: RelevanceContext) -> Relevance:
        """Relevant only where the quarantine agent is deployed (Plan 00330)."""
        return quarantine_agent_relevance(context)

    # ── Effective config (mode: additive | replace) ─────────────────────────

    def _effective_globs(self) -> list[str]:
        return self._merge_list(_SEED_PATH_GLOBS, self._flaggable_path_globs)

    def _effective_shapes(self) -> list[tuple[str, re.Pattern[str]]]:
        """Built-in content-revealing shapes plus any project-supplied extras.

        Unlike ``_effective_globs``, this is ALWAYS additive regardless of
        ``mode``: removing the built-in git/grep shapes would leave the
        handler unable to detect the exact leak it exists for, so there is
        no supported way to replace them — only to extend the set.
        """
        project_raw = [
            str(p) for p in (self._extra_content_revealing_patterns or []) if str(p).strip()
        ]
        pairs = list(_CONTENT_REVEALING_PATTERNS) + [
            (_CUSTOM_SHAPE_LABEL, pattern) for pattern in project_raw
        ]
        compiled = ((label, _compiled_shape_pattern(pattern)) for label, pattern in pairs)
        return [(label, pattern) for label, pattern in compiled if pattern is not None]

    def _merge_list(self, seed: tuple[str, ...], configured: list[str] | None) -> list[str]:
        """Merge a built-in seed list with the project's configured list.

        ``replace`` discards the seed entirely; anything else (including the
        default) appends project entries to the seed, deduplicated.
        """
        project = [str(entry) for entry in (configured or []) if str(entry).strip()]
        if self._mode == _MODE_REPLACE:
            return project
        merged: list[str] = list(seed)
        for entry in project:
            if entry not in merged:
                merged.append(entry)
        return merged

    # ── Matching ────────────────────────────────────────────────────────────

    def matches(self, hook_input: dict[str, Any]) -> bool:
        return self._matched_reason(hook_input) is not None

    def _matched_reason(self, hook_input: dict[str, Any]) -> tuple[str, str, str | None] | None:
        """``(shape_label, matched_glob, remedy)`` for the first revealing segment, or None.

        ``remedy`` is set only for a recursive search, where the usual advice to
        delegate to the quarantine agent is wrong: it names the exclusion to add.
        A search whose roots cannot be placed is reported with ``_UNPLACED_LABEL``
        only when NO segment is positively revealing: a found finding outranks
        an unknown one, wherever in the command each sits.
        """
        if not isinstance(hook_input, dict):
            return None
        tool_name = hook_input.get(HookInputField.TOOL_NAME)
        # `Glob` is deliberately not judged: it returns file NAMES, never content, so
        # it is the tool-call twin of `ls`/`find`, which the Bash rule leaves alone.
        if tool_name not in (ToolName.BASH, ToolName.GREP):
            return None

        globs = tuple(self._effective_globs())
        if not globs:
            return None

        raw_cwd = hook_input.get(HookInputField.CWD)
        cwd = raw_cwd if isinstance(raw_cwd, str) else None

        try:
            if tool_name == ToolName.GREP:
                return _grep_tool_reaches(hook_input.get(HookInputField.TOOL_INPUT), globs, cwd)
            command = get_bash_command(hook_input) or ""
            shapes = self._effective_shapes()
            if not command or not shapes:
                return None
            return self._revealing_segment(command, globs, shapes, cwd)
        except ResolutionFailedError:
            # Plan 00623: a word that cannot be placed is a finding (denied), never the
            # unknown-verdict route an unplaced search root takes.
            logger.exception("flaggable_content_channel_guard: placing the command's words failed")
            finding = fail_closed_finding(globs, _UNRESOLVED_LABEL)
            return None if finding is None else (_UNRESOLVED_LABEL, finding[0], None)

    def _revealing_segment(
        self,
        command: str,
        globs: tuple[str, ...],
        shapes: list[tuple[str, re.Pattern[str]]],
        cwd: str | None,
    ) -> tuple[str, str, str | None] | None:
        """The body of :meth:`_matched_reason` once its inputs are known."""
        unplaced: tuple[str, str, str | None] | None = None
        # Where the shell is: a `git -C` is placed from here AND from the payload cwd.
        shell_cwd = cwd
        for segment, piped_in in command_segments(command):
            for label, pattern in shapes:
                if pattern.search(segment):
                    mention = sfm.find_protected_mention(
                        _without_cover_values(segment, globs), globs
                    )
                    if mention is not None:
                        return (label, mention, None)
            reached = _recursive_search_reaches(
                segment, globs, cwd=cwd, piped_in=piped_in, shell_cwd=shell_cwd
            )
            shell_cwd = _shell_directory_after(segment, shell_cwd)
            if reached is not None and reached.unplaced:
                unplaced = unplaced or (_UNPLACED_LABEL, reached.glob, None)
            elif reached is not None:
                return (_RECURSIVE_SEARCH_LABEL, reached.glob, reached.remedy)
        return unplaced

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's blocking behaviour."""
        return [_RULE]

    # ── Handling ────────────────────────────────────────────────────────────

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny with a verbose-first/terse-after explanation.

        Verbosity is decided per (transcript_path, rule_id) via the shared
        DisclosureTracker (Plan 00116, Decision G). The matched shape label
        and glob are appended on every fire — they change per invocation, so
        they are not part of the static teaching content.
        """
        matched = self._matched_reason(hook_input)
        if matched is None:
            return GatingResult(decision=Decision.ALLOW)

        shape_label, glob, remedy = matched

        if shape_label == _UNRESOLVED_LABEL:
            return GatingResult(
                decision=Decision.DENY,
                reason=(
                    f"BLOCKED [{RuleID.FLAGGABLE_CONTENT_CHANNEL}]: where this command's words "
                    f"lead could not be worked out, so it may read the flaggable directory "
                    f"matched by `{glob}`.\n\n"
                    "Name literal paths, or delegate any review of flagged content to the "
                    "quarantine subagent (hooks-daemon-opus-security)."
                ),
                cause=DenyCause.WORD_PLACEMENT_UNRESOLVED,
            )

        if shape_label == _UNPLACED_LABEL:
            return unknown_verdict_allow(
                "flaggable_content_channel_guard",
                "a recursive search whose roots or exclusions could not be placed (a shell "
                "expansion, unparseable quoting, a `git --git-dir`/`--work-tree`, unknown "
                "pathspec magic, or a "
                "relative root with no working directory), so it is not known whether it "
                "reaches the flaggable directory",
                "Name explicit roots that do not contain the flagged directory, or add the "
                "exclusion as a literal flag; delegate any review of flagged content to the "
                "quarantine subagent",
            )

        if shape_label == _RECURSIVE_SEARCH_LABEL:
            return GatingResult(
                decision=Decision.DENY,
                reason=(
                    f"BLOCKED [{RuleID.FLAGGABLE_CONTENT_CHANNEL}]: a recursive search can read "
                    f"the flaggable directory matched by `{glob}`.\n\n"
                    f"{remedy or _NO_REMEDY}\n\n"
                    "Do not open the flagged content here; delegate its review to the "
                    "quarantine subagent (hooks-daemon-opus-security)."
                ),
            )

        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure
        formatter = RuleFormatter()

        if transcript_path and tracker.was_disclosed(
            transcript_path, RuleID.FLAGGABLE_CONTENT_CHANNEL
        ):
            message = formatter.terse(_RULE)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.FLAGGABLE_CONTENT_CHANNEL)
            message = formatter.verbose(_RULE)

        message += f"\n\nMatched shape: `{shape_label}`, matched glob: `{glob}`"

        return GatingResult(decision=Decision.DENY, reason=message)

    # ── Guidance surfaces ───────────────────────────────────────────────────

    def get_claude_md(self) -> str | None:
        return (
            "## flaggable_content_channel_guard — no content-revealing git/grep "
            "over flaggable paths\n\n"
            "Ships disabled (opt-in). When enabled, DENIES a Bash command "
            "segment whose SHAPE reveals file content — `git diff`, "
            "`git show`, `git log -p`/`--patch`, `git add -p`/`--patch`, or "
            "`grep`/`egrep`/`fgrep`/`rg` — when it also references a path "
            "matching a configured `flaggable_path_globs` entry. A plain "
            "`git status`, `git log` (no `-p`), or `git add <path>` (no "
            "`-p`) is NOT content-revealing and stays allowed.\n\n"
            "**Recursive searches** (`grep -r`, `rg`, `git grep`) are denied "
            "when a root they search (the working directory, if none is "
            "named) contains a flaggable directory, unless they exclude it: "
            "`grep -r --exclude-dir=<name>`, `rg -g '!<path>/**'`, or "
            "`git grep PATTERN -- ':!<path>'` (path relative to the working "
            "directory). The deny message prints the exact flag. Searches "
            "whose roots lie off the flagged directory are allowed. A recursive "
            "search whose roots or exclusions CANNOT be placed (a shell expansion "
            "such as `$DIR`, unparseable quoting, `git --git-dir`/`--work-tree`, unknown "
            "pathspec magic, a relative root with no working directory) is ALLOWED with an "
            "advisory; a literal `git -C <dir>` is placed as `cd <dir>` would be, "
            "because the guard has no verdict; one root that positively reaches the "
            "flagged directory still denies the whole command.\n\n"
            "**A glob with no fixed directory** (a leading wildcard, e.g. "
            "`**/<name>-DETAIL*`) is excluded by naming the glob itself, written "
            "single-quoted: `rg -g '!**/<glob>'` (or the glob as configured when it is "
            '`**/`-led or holds no `/`), the Grep tool\'s `glob: "!**/<glob>"`, '
            "`grep -r --exclude='<name>'` when the glob is a name pattern "
            "(`**/<name>`), or `git grep PATTERN -- ':(exclude,glob)**/<glob>'` "
            "with every root at or below the working directory. A plain `':!**/<glob>'` "
            "is NOT accepted: without `glob` magic git's `**/` needs a directory, so a "
            "top-level match would still be read. EVERY flaggable glob must be covered; "
            "the deny message prints the exact flag.\n\n"
            "**The `Grep` tool** (Code Mode scripts call it directly) is judged "
            "as the `rg` it runs: a `path`/`file_path` naming a flaggable path is "
            "denied in every `output_mode`, and otherwise its root (the cwd when "
            "there is no `path`) is judged as a recursive search, with `glob` read "
            "as `rg -g` and `type` as `rg -t` (which excludes nothing). A `path` "
            "outside the flagged directory's tree is allowed; otherwise add "
            '`glob: "!**/<flagged-dir-name>/**"` — the unanchored form, because '
            "ripgrep anchors a glob at its working directory, not the search root, "
            "so `!<dir>/**` under a narrower `path` is not trusted. "
            "**The `Glob` tool is not judged**: it lists file "
            "names, never content, as `ls`/`find` do.\n\n"
            "**Why**: those shapes pull a flaggable file's content into "
            "context inside a routine command's output, with no deliberate "
            "Read at all — the one leak an agent-side convention cannot "
            "plug. Delegate the WHOLE review to the quarantine subagent "
            "instead; it owns the entire git cycle for flaggable files "
            "(stage, commit, push) and reports back a clean summary — "
            "confirm CI by status, never by diffing the content.\n\n"
            "**Configure** via `handlers.pre_tool_use."
            "flaggable_content_channel_guard.options`: "
            "`flaggable_path_globs` (default empty — inert until "
            "configured) plus `mode: additive` (default) or `replace` "
            "(governs only the path-glob list); "
            "`extra_content_revealing_patterns` (raw regexes) always "
            "EXTENDS the built-in git/grep shape set — there is no "
            "supported way to remove the built-in shapes, since that would "
            "leave the handler unable to detect the leak it exists for.\n\n"
            "**There is NO escape hatch.** An agent that could type its own "
            "justification would have self-authorised the disclosure this "
            "guard exists to prevent. Only a human may lift it, by editing "
            "config."
        )

    def get_acceptance_tests(self) -> list[Any]:
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        fixture = "tests/fixtures/cyber-flag/DO-NOT-READ-cyber-flag-context-fixture.txt"
        # Stated once; the prose is rendered from it (Plan 00243).
        grep_probe = ToolPayload(
            tool_name=ToolName.GREP, tool_input={"pattern": "mechanics", "path": fixture}
        )
        glob_probe = ToolPayload(
            tool_name=ToolName.GLOB, tool_input={"pattern": "tests/fixtures/cyber-flag/**"}
        )
        return [
            AcceptanceTest(
                title="Grep tool over a flaggable path is denied",
                command=grep_probe.as_instruction(),
                tool_payload=grep_probe,
                description=(
                    "Code Mode scripts call Grep directly; a Grep naming a flaggable "
                    "path is a content search and is denied before it runs."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"R-FLAGGABLE-CONTENT-CHANNEL"],
                safety_notes="Denied before execution — the search never runs.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Glob tool over a flaggable path is NOT denied",
                command=glob_probe.as_instruction(),
                tool_payload=glob_probe,
                description="Glob lists file names, never content, so it stays allowed.",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Glob returns names only; no flagged content enters context.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git diff over a flaggable path is denied",
                command=f"git diff {fixture}",
                dispatch_as_bash=True,
                description=(
                    "`git diff` on a path matching a configured flaggable glob "
                    "is denied before the diff ever runs."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"R-FLAGGABLE-CONTENT-CHANNEL", r"git diff"],
                safety_notes=(
                    "Denied before execution — the diff never runs; requires "
                    "the handler enabled with the fixture path configured "
                    "(dogfooded in this repo)."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="grep over a flaggable path is denied",
                command=f"grep mechanics {fixture}",
                dispatch_as_bash=True,
                description=("grep content search on a flaggable path is denied before it runs."),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"R-FLAGGABLE-CONTENT-CHANNEL"],
                safety_notes="Denied before execution — grep never runs.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="git status on a flaggable path is NOT denied",
                command=f"git status {fixture}",
                dispatch_as_bash=True,
                description=(
                    "A non-content-revealing shape stays allowed even when it "
                    "names a flaggable path."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="git status is read-only and non-revealing; safe to run.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.SONNET,
                requires_main_thread=False,
            ),
        ]


# ── Recursive searches: which directories can they reach? ───────────────────
#
# A grep/rg that descends a directory reads every file under it, so naming
# ``tests/`` (or nothing, meaning the working directory) reaches a flagged
# directory beneath it without ever mentioning it. Conversely a search whose
# named paths all lie off the flagged tree, or that explicitly excludes every
# flagged directory it would reach, cannot read it.

_RECURSIVE_SEARCH_LABEL: Final[str] = "recursive grep/rg search reaching a flaggable directory"
_NO_REMEDY: Final[str] = "Name explicit narrower roots that do not contain the flagged directory."
_UNPLACED_LABEL: Final[str] = "recursive search whose roots could not be placed"
#: A word whose place could not be worked out (a ResolutionFailedError): DENIED, unlike the above.
_UNRESOLVED_LABEL: Final[str] = "command whose words could not be placed"
_GREP_SHAPE: Final[re.Pattern[str]] = re.compile(r"\b(?:grep|egrep|fgrep|zgrep|rg)\b")
_NEGATION: Final[str] = "!"
# Git pathspec exclusions: short `:!`/`:^` (no further magic, an optional `:` ends it), and
# long `:(exclude)` with at most `glob` beside it. Any other magic is not read.
_GIT_SHORT_EXCLUDE: Final[tuple[str, ...]] = (":!", ":^")
_GIT_SHORT_MAGIC_END: Final[str] = ":"
_GIT_SHORT_MAGIC_CHARS: Final[str] = "/!^"
_GIT_LONG_MAGIC: Final[re.Pattern[str]] = re.compile(
    r"^:\((?P<magic>[^)]*)\)(?P<body>.*)$", re.DOTALL
)
_GIT_MAGIC_SEPARATOR: Final[str] = ","
_GIT_MAGIC_EXCLUDE: Final[str] = "exclude"
_GIT_MAGIC_GLOB: Final[str] = "glob"
_GIT_GLOB_EXCLUDE: Final[str] = ":(exclude,glob)"
# Literal pathspecs read every magic prefix as part of a file name, so no exclusion holds.
_GIT_LITERAL_PATHSPECS: Final[tuple[str, ...]] = ("--literal-pathspecs", "GIT_LITERAL_PATHSPECS")
#: A glob prefix matching zero or more directories, in rg globs and git `glob` magic alike.
_ANY_DEPTH: Final[str] = "**/"
_EXCLUDE_OPTION: Final[str] = "--exclude"
#: Separate-word options whose single-quoted value may be an exclusion of an unrooted glob.
_COVER_OPTIONS: Final[frozenset[str]] = frozenset({"-g", "--glob", "--iglob", _EXCLUDE_OPTION})
#: Their attached spellings; ``-g`` also takes its value glued on (``-g'!x'``).
_COVER_ATTACHED_PREFIXES: Final[tuple[str, ...]] = ("--glob=", "--iglob=", "--exclude=", "-g")
_PATH_SEPARATOR: Final[str] = "/"
# grep options that can re-include a file an --exclude dropped (GNU: the last matching
# --include/--exclude wins) or add exclusion rules the guard does not read. GNU grep accepts
# unambiguous abbreviations, so these are prefixes of the spelled option.
_GREP_COVER_VOIDING_PREFIXES: Final[tuple[str, ...]] = ("--inc", "--exclude-f")
# rg options after which the guard does not trust a -g exclusion to keep a file unread.
_RG_COVER_VOIDING_PREFIXES: Final[tuple[str, ...]] = ("--no-ignore", "--hidden", "--unrestricted")
#: Root names that can only be a directory, never a file a flaggable glob names.
_DIRECTORY_ONLY_NAMES: Final[frozenset[str]] = frozenset({"", ".", ".."})
#: An rg short-flag cluster carrying -u (unrestricted) or -. (hidden).
_RG_UNRESTRICTED_CLUSTER: Final[re.Pattern[str]] = re.compile(r"^-[A-Za-z.]*[u.][A-Za-z.]*$")
_WILDCARD_CHARS: Final[str] = "*?[{"
_SHELL_EXPANSION: Final[re.Pattern[str]] = re.compile(r"[$`]")
# An unquoted `)` ending a segment closes a subshell (a quoted `')'` ends in a quote).
_SUBSHELL_CLOSE: Final[re.Pattern[str]] = re.compile(r"\s\)\s*$")
_CORE_WORKTREE_REMEDY: Final[str] = (
    "A `core.worktree` override (`-c` or `--config-env`) moves the tree `git grep` reads "
    "to one a configuration value names (a relative value is resolved from the git dir), "
    "so neither `-C` nor an exclusion places it. Drop the override and search named roots "
    "outside the flagged directory."
)
_HIDDEN_DIRECTORY_REMEDY: Final[str] = (
    "The search names a directory this hook cannot see (`~+`, `~-` or a `~N` "
    "directory-stack entry, or an `xargs`/`parallel` replacement token as the `git -C` "
    "value), so where it reads is unknown. Name the directory literally (an absolute "
    "path or one relative to the working directory) outside the flagged directory."
)


@dataclass(frozen=True)
class _Reach:
    """A flaggable glob a recursive search can read, and the exact way out (if any)."""

    glob: str
    remedy: str | None
    unplaced: bool = False  # the roots could not be placed: no verdict, not a finding


@dataclass(frozen=True)
class _GitExclusion:
    """A ``git grep`` exclusion pathspec: its pattern, and whether ``glob`` magic reads it."""

    body: str
    glob: bool


def _git_exclusion(operand: str) -> _GitExclusion | None:
    """The exclusion a ``git grep`` operand names, or None when it is not one this guard reads."""
    short = next((m for m in _GIT_SHORT_EXCLUDE if operand.startswith(m)), None)
    if short is not None:
        body = operand.removeprefix(short)
        if body.startswith(_GIT_SHORT_MAGIC_END):
            return _GitExclusion(body.removeprefix(_GIT_SHORT_MAGIC_END), glob=False)
        # `:!/x` adds `top` magic (root-relative), which the cwd-relative reading would misplace.
        if not body or body[0] in _GIT_SHORT_MAGIC_CHARS:
            return None
        return _GitExclusion(body, glob=False)
    match = _GIT_LONG_MAGIC.match(operand)
    if match is None:
        return None
    words = {word.strip() for word in match["magic"].split(_GIT_MAGIC_SEPARATOR)}
    if _GIT_MAGIC_EXCLUDE not in words or not words <= {_GIT_MAGIC_EXCLUDE, _GIT_MAGIC_GLOB}:
        return None
    return _GitExclusion(match["body"], glob=_GIT_MAGIC_GLOB in words)


def _has_wildcard(component: str) -> bool:
    return any(char in component for char in _WILDCARD_CHARS)


def _literal_head(path: str) -> str:
    """``path`` up to, not including, its first wildcard component."""
    components = path.split("/")
    cut = next((i for i, part in enumerate(components) if _has_wildcard(part)), len(components))
    head = "/".join(components[:cut])
    return head or ("/" if path.startswith("/") else ".")


def _root_relative_components(path: str, *, cwd: str | None, root: str | None) -> list[str] | None:
    """Directory components a search rooted at ``path`` starts from, relative to the project.

    ``[]`` is the project root itself; ``[".."]`` marks a path outside the
    project. ``None`` means the path cannot be placed, so the caller fails
    closed: a shell expansion, or a relative path with no working directory.
    """
    if _SHELL_EXPANSION.search(path):
        return None
    head = expand_tilde(_literal_head(path))
    if head is None:
        # The caller denies a root under `~+`/`~-` before it gets here (`unknown_tilde`).
        return None
    if not posixpath.isabs(head):
        if cwd is None or not posixpath.isabs(cwd):
            return None
        head = posixpath.join(cwd, head)
    base = root or cwd
    if base is None:
        return None
    relative = posixpath.relpath(posixpath.normpath(head), posixpath.normpath(base))
    if relative == ".":
        return []
    return relative.split("/")


def _flagged_components(glob: str) -> list[str]:
    """Literal leading directory components of a flaggable glob (empty: anywhere)."""
    components = glob.removeprefix("./").split("/")
    cut = next((i for i, part in enumerate(components) if _has_wildcard(part)), len(components))
    return [part for part in components[:cut] if part]


def _is_prefix(shorter: list[str], longer: list[str]) -> bool:
    return longer[: len(shorter)] == shorter


def _shell_directory_after(segment: str, shell_cwd: str | None) -> str | None:
    """Where the shell is after ``segment``; None once a move cannot be placed."""
    try:
        words = linear_shlex.split(segment)
    except ValueError:
        return shell_cwd
    return shell_directory_after(words, shell_cwd)


def _relocated_git_reaches(
    words: list[str],
    globs: tuple[str, ...],
    *,
    cwd: str | None,
    shell_cwd: str | None,
    piped_in: bool,
) -> _Reach | None:
    """What a relocated ``git grep`` can read (Plan 00618 S-1 second review, F1/F2).

    Placed from where the shell is after any ``cd`` earlier in the command AND
    from the payload cwd: judging both loses nothing either alone denied. Only
    the shell's placement is where git really runs, so only there does a ``-C``
    above the project count as reading all of it. A ``-C`` the hook cannot see
    at all (``~+``/``~-``/``~N``, an ``xargs`` replacement token) denies; one
    built by an ordinary expansion stays an unplaced warning (Plan 00478).
    """
    unplaced: _Reach | None = None
    for base, runs_here in ((shell_cwd, True), (cwd, False)):
        if not runs_here and base == shell_cwd:
            continue
        placement = git_placement(words, base)
        if placement.hidden:
            return _Reach(globs[0], _HIDDEN_DIRECTORY_REMEDY)
        if placement.unplaceable or placement.foreign or placement.directory is None:
            unplaced = unplaced or _Reach(globs[0], None, unplaced=True)
            continue
        reached = _search_reaches(
            words,
            globs,
            cwd=placement.directory,
            piped_in=piped_in,
            git_runs_here=runs_here,
        )
        if reached is not None and not reached.unplaced:
            return reached
        unplaced = unplaced or reached
    return unplaced


def _recursive_search_reaches(
    segment: str,
    globs: tuple[str, ...],
    *,
    cwd: str | None,
    piped_in: bool,
    shell_cwd: str | None = None,
) -> _Reach | None:
    """The flaggable glob a recursive search in ``segment`` can read, else None.

    A ``git -C`` is placed from both ``cwd`` (the payload) and ``shell_cwd``
    (after any earlier ``cd``); see :func:`_git_directories`.
    """
    if not _GREP_SHAPE.search(segment):
        return None
    try:
        words = linear_shlex.split(segment)
    except ValueError:
        return _Reach(globs[0], None, unplaced=True)
    if _SUBSHELL_CLOSE.search(segment):
        # `( cd sub; git -C ../x grep r )`: the `)` closes the subshell, it is not a pathspec.
        words = words[:-1]
    found = search_command(words)
    if found is None or not found[2]:
        return _search_reaches(words, globs, cwd=cwd, piped_in=piped_in)
    if git_overrides_worktree(words):
        return _search_reaches(words, globs, cwd=cwd, piped_in=piped_in)
    return _relocated_git_reaches(words, globs, cwd=cwd, shell_cwd=shell_cwd, piped_in=piped_in)


# ── The Grep tool (Plan 00650 Task 2.3) ─────────────────────────────────────
#
# In Code Mode a script calls `Grep` directly. It is ripgrep, and every output
# mode reveals content: `content` prints the lines, and `files_with_matches` or
# `count` still answer whether a file holds the pattern. So it is judged as the
# Bash rule judges the `rg` it runs: a target naming the flagged directory is a
# content search over it, and otherwise the call is placed as
# `rg -e PATTERN [-t TYPE] [-g GLOB] -- [PATH...]`, so a pathless call searches
# the cwd, `type` counts for exactly what `rg -t` counts for in Bash (nothing:
# the flaggable glob covers every file under the directory, whatever its
# extension), and `glob` is read as `-g`. A positive glob (`*.py`) is not an
# exclusion for the same reason.
#
# Where a `-g` glob is anchored decides what it excludes. ripgrep anchors it at
# its WORKING directory, not the search root (probed on rg 14: from the
# project, `rg x a/b -g '!flag/**'` still reads `a/b/flag`), and the Grep tool
# does not document which directory it runs rg in. So a Grep is judged twice,
# with the glob anchored at the payload cwd and at each search root, and must
# get through both: an unanchored exclusion (`!**/<dir>/**`, `!<dir>`) does,
# because it matches at any depth, and that is the form the deny suggests.

_GREP_TOOL_LABEL: Final[str] = "Grep tool content search"
#: The ``_remedy`` tool key for a Grep tool call (not a command name).
_GREP_TOOL: Final[str] = "Grep tool"
_GREP_TOOL_GLOB_FIELD: Final[str] = "glob"
_GREP_TOOL_TYPE_FIELD: Final[str] = "type"
#: The pattern never decides where a search reads, so a fixed stand-in is placed for it.
_GREP_TOOL_PATTERN_STANDIN: Final[str] = "pattern"
_CURRENT_DIRECTORY: Final[str] = "."


def _grep_tool_reaches(
    tool_input: Any, globs: tuple[str, ...], cwd: str | None
) -> tuple[str, str, str | None] | None:
    """``(shape_label, matched_glob, remedy)`` for a Grep tool call that can read a flagged path.

    A finding under either glob anchoring denies; an unplaced reading is
    reported only when neither found anything (the Bash ordering).
    """
    if not isinstance(tool_input, dict):
        return None
    targets = grep_targets(tool_input)
    for target in targets:
        mention = sfm.find_protected_mention(shlex.quote(target), globs)
        if mention is not None:
            return (_GREP_TOOL_LABEL, mention, None)
    options = [TOOL_RG, "-e", _GREP_TOOL_PATTERN_STANDIN]
    for field, flag in ((_GREP_TOOL_TYPE_FIELD, "-t"), (_GREP_TOOL_GLOB_FIELD, "-g")):
        value = tool_input.get(field)
        if isinstance(value, str) and value:
            options += [flag, value]
    # Anchored at the payload cwd, then at each search root on its own.
    readings: list[_Reach | None] = [
        _search_reaches(
            [*options, "--", *targets], globs, cwd=cwd, piped_in=False, remedy_tool=_GREP_TOOL
        )
    ]
    for target in targets or [_CURRENT_DIRECTORY]:
        root = _absolute_directory(target, cwd)
        readings.append(
            _Reach(globs[0], None, unplaced=True)
            if root is None
            else _search_reaches(
                [*options, "--", _CURRENT_DIRECTORY],
                globs,
                cwd=root,
                piped_in=False,
                remedy_tool=_GREP_TOOL,
            )
        )
    found = next((r for r in readings if r is not None and not r.unplaced), None)
    if found is not None:
        return (_RECURSIVE_SEARCH_LABEL, found.glob, found.remedy)
    unplaced = next((r for r in readings if r is not None), None)
    return None if unplaced is None else (_UNPLACED_LABEL, unplaced.glob, None)


def _absolute_directory(path: str, cwd: str | None) -> str | None:
    """``path`` as a normalised absolute path, or None when it cannot be placed."""
    if _SHELL_EXPANSION.search(path):
        return None
    expanded = expand_tilde(path)
    if expanded is None:
        return None
    if not posixpath.isabs(expanded):
        if cwd is None or not posixpath.isabs(cwd):
            return None
        expanded = posixpath.join(cwd, expanded)
    return posixpath.normpath(expanded)


def _search_reaches(
    words: list[str],
    globs: tuple[str, ...],
    *,
    cwd: str | None,
    piped_in: bool,
    git_runs_here: bool = False,
    remedy_tool: str | None = None,
) -> _Reach | None:
    """The flaggable glob the recursive search ``words`` can read, else None.

    ``remedy_tool`` names who the remedy is written for when that is not the
    command in ``words`` (the Grep tool, judged as the ``rg`` it runs).

    A search whose roots or exclusions cannot be placed (unparseable quoting, a
    shell expansion, a relative path with no working directory, a ``git -C``
    built by expansion, ``--git-dir``/``--work-tree``, unknown pathspec magic)
    is reported as ``unplaced`` (Plan 00478):
    no verdict, so the caller warns. A root that DOES reach a flagged directory
    is returned as a finding even when another root of the same search cannot
    be placed. A root under a tilde the hook cannot place (``~+``, ``~-``)
    denies, exclusions or not. ``git_runs_here`` says ``cwd`` is where a
    relocated ``git grep`` really runs: a root above the project from there
    holds the whole project, which ``git grep --no-index`` reads.
    """
    unplaceable = _Reach(globs[0], None, unplaced=True)
    found = search_command(words)
    if found is None:
        return None
    tool, start, _relocated = found
    scan = scan_options(words[start:], tool=tool, command=words[start - 1])
    if not scan.recursive:
        return None
    if any(unknown_tilde(word) for word in words):
        return _Reach(globs[0], _HIDDEN_DIRECTORY_REMEDY)
    if tool == TOOL_GIT and git_overrides_worktree(words):
        # The override names the tree git reads, so no `-C` or exclusion places it: fail closed.
        return _Reach(globs[0], _CORE_WORKTREE_REMEDY)
    pathspec_excludes: list[str] = []
    pathspec_globs: list[str] = []
    unplaced = False
    roots = scan.operands
    if tool == TOOL_GIT:
        roots = []
        literal = any(mark in word for word in words for mark in _GIT_LITERAL_PATHSPECS)
        for operand in scan.operands:
            exclusion = None if literal else _git_exclusion(operand)
            if exclusion is not None:
                (pathspec_globs if exclusion.glob else pathspec_excludes).append(exclusion.body)
            elif operand.startswith(":"):
                unplaced = True
            else:
                roots.append(operand)
    if (
        (scan.default_root_possible or not roots)
        and not unplaced
        and not (tool == TOOL_RG and piped_in)
    ):
        # rg reads a piped stdin instead; grep -r and git grep search the cwd.
        roots = [*roots, "."]
    project_root = resolve_project_root()
    cwd_components = _cwd_components(cwd, project_root)
    for search_root in roots:
        searched = _root_relative_components(search_root, cwd=cwd, root=project_root)
        if searched is None:
            unplaced = True
            continue
        # A git pathspec is relative to the cwd, so it covers only roots at or below it.
        below_cwd = (
            cwd_components is not None
            and searched[:1] != [".."]
            and _is_prefix(cwd_components, searched)
        )
        if searched[:1] == [".."]:
            if not git_runs_here or any(part != ".." for part in searched):
                continue
            # A relocated git searching an ancestor of the project reads all of it.
            searched = []
        for glob in globs:
            flagged = _flagged_components(glob)
            if not (_is_prefix(searched, flagged) or _is_prefix(flagged, searched)):
                continue
            if _excludes_flagged(
                flagged, searched, cwd_components, scan, tool=tool, pathspecs=pathspec_excludes
            ):
                continue
            if not flagged and _excludes_unrooted(
                glob,
                scan,
                tool=tool,
                pathspec_globs=pathspec_globs,
                below_cwd=below_cwd,
                arguments=words[start:],
                search_root=search_root,
            ):
                continue
            return _Reach(
                glob, _remedy(glob, flagged, searched, cwd_components, remedy_tool or tool)
            )
    return unplaceable if unplaced else None


def _cwd_components(cwd: str | None, root: str | None) -> list[str] | None:
    """The payload cwd as components below the project root, or None if it is not below it."""
    if cwd is None:
        return None
    placed = _root_relative_components(".", cwd=cwd, root=root)
    return None if placed is None or placed[:1] == [".."] else placed


def _excluded_directory(
    written: str, flagged: list[str], searched: list[str], cwd_components: list[str] | None
) -> bool:
    """Whether the cwd-relative path ``written`` names a flagged directory below the search root.

    Only a literal path counts (no wildcard): ``tests/fixtures`` excludes
    ``tests/fixtures/cyber-flag`` too, but only when that excluded directory
    lies strictly below the search root, where the search would otherwise enter it.
    """
    components = [part for part in written.removeprefix("./").strip("/").split("/") if part]
    if (
        not components
        or cwd_components is None
        or any(_has_wildcard(part) or part in (".", "..") for part in components)
    ):
        return False
    depth = len(cwd_components) + len(components)
    return depth > len(searched) and flagged[:depth] == cwd_components + components


def _excluded_name(name: str, flagged: list[str], searched: list[str]) -> bool:
    """Whether the bare directory ``name`` matches a flagged component below the search root."""
    return not _has_wildcard(name) and name in flagged[len(searched) :] and name not in (".", "..")


def _rg_glob_excludes(
    body: str, flagged: list[str], searched: list[str], cwd_components: list[str] | None
) -> bool:
    """Whether one negated rg glob (without its ``!``) excludes a flagged directory.

    rg globs follow gitignore rules relative to the cwd: a pattern with no
    slash except a trailing one matches that name at any depth, any other
    pattern is anchored to the cwd.
    """
    body = body.removesuffix("/")
    if body.startswith("**/"):
        name = body[3:].removesuffix("/**")
        return "/" not in name and _excluded_name(name, flagged, searched)
    anchored = "/" in body
    body = body.removesuffix("/**")
    if anchored:
        return _excluded_directory(body, flagged, searched, cwd_components)
    return _excluded_name(body, flagged, searched)


def _excludes_flagged(
    flagged: list[str],
    searched: list[str],
    cwd_components: list[str] | None,
    scan: SearchArguments,
    *,
    tool: str,
    pathspecs: list[str],
) -> bool:
    """Whether the search explicitly excludes a flagged directory it would otherwise enter.

    Conservative: a root at or inside the flagged directory, an unanchored
    glob with no fixed directory (see :func:`_excludes_unrooted`), and anything
    not recognised all answer False.
    """
    if not flagged or len(searched) >= len(flagged):
        return False
    if tool == TOOL_GREP:
        return any(
            _excluded_name(name.rstrip("/"), flagged, searched) for name in scan.exclude_dirs
        )
    if tool == TOOL_GIT:
        return any(
            _excluded_directory(path, flagged, searched, cwd_components) for path in pathspecs
        )
    # rg: one un-negated glob could re-include the directory, so none is tolerated.
    if not scan.globs or not all(glob.startswith(_NEGATION) for glob in scan.globs):
        return False
    return any(
        _rg_glob_excludes(glob.removeprefix(_NEGATION), flagged, searched, cwd_components)
        for glob in scan.globs
    )


def _unanchored_form(glob: str) -> str | None:
    """``glob`` led by ``**/``, matching at any depth wherever it is anchored.

    None for a glob anchored at the project root (a leading ``/``): no
    exclusion written relative to a search's cwd is trusted to place it.
    """
    plain = glob.removeprefix("./")
    if not plain or plain.startswith(_PATH_SEPARATOR):
        return None
    return plain if plain.startswith(_ANY_DEPTH) else _ANY_DEPTH + plain


def _basename_pattern(glob: str) -> str | None:
    """The name pattern ``glob`` matches at any depth, or None when it holds a directory part."""
    if _unanchored_form(glob) is None:
        return None
    name = glob.removeprefix("./").removeprefix(_ANY_DEPTH)
    return name if name and _PATH_SEPARATOR not in name else None


def _excludes_unrooted(
    glob: str,
    scan: SearchArguments,
    *,
    tool: str,
    pathspec_globs: list[str],
    below_cwd: bool,
    arguments: list[str],
    search_root: str,
) -> bool:
    """Whether the search excludes a flaggable glob that has no literal directory (issue #598).

    Only exact spellings count, each one verified to match at every depth:

    - rg (and the Grep tool): a negated glob equal to ``**/<glob>``, or to the
      glob itself when that is ``**/``-led or holds no ``/`` (gitignore rules
      anchor any other slashed glob at rg's cwd). No positive glob may stand
      beside it, as in :func:`_excludes_flagged`.
    - grep -r: ``--exclude=<name>`` when the glob is a name pattern.
    - git grep: ``:(exclude,glob)**/<glob>`` (or the glob when ``**/``-led), with
      the root at or below the cwd the pathspec is relative to. Without
      ``glob`` magic, ``*`` crosses ``/`` and ``**/`` needs a directory, so a
      top-level match would stay searched.

    Never for a root the glob could name itself (:func:`_root_may_match`): a path
    given on the command line is searched whatever the exclusion says. Never for
    grep beside ``--include``/``--exclude-from``, nor for rg beside an option
    that widens what it reads (:func:`_cover_voided`).
    """
    if _root_may_match(search_root, glob) or _cover_voided(arguments, tool=tool):
        return False
    if tool == TOOL_GREP:
        name = _basename_pattern(glob)
        return name is not None and name in scan.excludes
    if tool == TOOL_GIT:
        return below_cwd and any(body in _git_cover_bodies(glob) for body in pathspec_globs)
    accepted = _rg_cover_bodies(glob)
    if (
        not accepted
        or not scan.globs
        or not all(entry.startswith(_NEGATION) for entry in scan.globs)
    ):
        return False
    return any(entry.removeprefix(_NEGATION) in accepted for entry in scan.globs)


def _root_may_match(search_root: str, glob: str) -> bool:
    """Whether the named search root could itself be a file the glob matches.

    A wildcard root is expanded (by the shell, or by git's pathspec) into names
    the guard cannot see, so it may match. Otherwise the root's last component
    is compared, case-folded, with the glob's last component; ``.``, ``..`` and the
    filesystem root name directories only.
    """
    if _has_wildcard(search_root):
        return True
    name = posixpath.basename(posixpath.normpath(search_root)).casefold()
    if name in _DIRECTORY_ONLY_NAMES:
        return False
    pattern = glob.rstrip(_PATH_SEPARATOR).rsplit(_PATH_SEPARATOR, 1)[-1].casefold()
    return fnmatch.fnmatchcase(name, pattern)


def _cover_voided(arguments: list[str], *, tool: str) -> bool:
    """Whether an option among ``arguments`` could put an excluded file back in the search."""
    if tool == TOOL_GREP:
        return any(word.startswith(_GREP_COVER_VOIDING_PREFIXES) for word in arguments)
    if tool == TOOL_RG:
        return any(
            word.startswith(_RG_COVER_VOIDING_PREFIXES) or _RG_UNRESTRICTED_CLUSTER.match(word)
            for word in arguments
        )
    return False


def _rg_cover_bodies(glob: str) -> set[str]:
    """The negated-glob bodies rg reads as excluding ``glob`` at every depth (empty: none)."""
    form = _unanchored_form(glob)
    if form is None:
        return set()
    plain = glob.removeprefix("./")
    bodies = {form, _ANY_DEPTH + plain}
    if _PATH_SEPARATOR not in plain:
        bodies.add(plain)
    return bodies


def _git_cover_bodies(glob: str) -> set[str]:
    """The ``:(exclude,glob)`` bodies that exclude ``glob`` at every depth below the cwd."""
    form = _unanchored_form(glob)
    return set() if form is None else {form, _ANY_DEPTH + glob.removeprefix("./")}


def _is_cover_value(option: str, value: str, globs: tuple[str, ...]) -> bool:
    """Whether ``value``, given to ``option`` ('' for a git operand), excludes an unrooted glob."""
    unrooted = [glob for glob in globs if not _flagged_components(glob)]
    if option == _EXCLUDE_OPTION:
        return any(value == _basename_pattern(glob) for glob in unrooted)
    if option:
        body = value.removeprefix(_NEGATION)
        return value.startswith(_NEGATION) and any(body in _rg_cover_bodies(g) for g in unrooted)
    exclusion = _git_exclusion(value)
    return (
        exclusion is not None
        and exclusion.glob
        and any(exclusion.body in _git_cover_bodies(glob) for glob in unrooted)
    )


def _single_quoted_value(raw: str) -> str | None:
    """The body of a wholly single-quoted shell word, which the shell passes on verbatim."""
    if len(raw) < 2 or raw[0] != "'" or raw[-1] != "'" or "'" in raw[1:-1]:
        return None
    return raw[1:-1]


def _without_cover_values(segment: str, globs: tuple[str, ...]) -> str:
    """``segment`` minus the exclusion values that cover an unrooted flaggable glob (issue #598).

    Such a value spells the flaggable glob itself, so the mention scan reads it
    as naming flagged files; but in filter position it is never opened. Only a
    wholly single-quoted value of a grep-family search is dropped (an unquoted
    one is glob-expanded by the shell into real file names), and only from the
    text the mention scan reads: whether the search reaches a flagged file is
    still judged on the whole segment by :func:`_search_reaches`.
    """
    try:
        if search_command(linear_shlex.split(segment)) is None:
            return segment
    except ValueError:
        return segment
    spans = shell_word_spans(segment)
    drop: list[tuple[int, int]] = []
    for index, (start, end) in enumerate(spans):
        raw = segment[start:end]
        if raw in _COVER_OPTIONS and index + 1 < len(spans):
            next_start, next_end = spans[index + 1]
            value = _single_quoted_value(segment[next_start:next_end])
            if value is not None and _is_cover_value(raw, value, globs):
                drop.append((start, next_end))
            continue
        attached = next((p for p in _COVER_ATTACHED_PREFIXES if raw.startswith(p)), None)
        value = _single_quoted_value(raw[len(attached) :] if attached else raw)
        if value is None:
            continue
        option = attached.rstrip("=") if attached else ""
        if _is_cover_value(option, value, globs):
            drop.append((start, end))
    for start, end in reversed(drop):
        segment = segment[:start] + segment[end:]
    return segment


def _unrooted_remedy(glob: str, tool: str) -> str:
    """The exact flag that excludes a flaggable glob with no literal directory."""
    form = _unanchored_form(glob)
    if form is None:
        return (
            f"The flaggable glob `{glob}` has no fixed directory and is anchored at the project "
            "root, so no exclusion is trusted for it. Search named files or narrower roots instead."
        )
    if tool == _GREP_TOOL:
        flag: str | None = f'glob: "!{form}"'
    elif tool == TOOL_GREP:
        name = _basename_pattern(glob)
        flag = f"--exclude={shlex.quote(name)}" if name else None
    elif tool == TOOL_RG:
        flag = f"-g {shlex.quote(_NEGATION + form)}"
    else:
        flag = f"{shlex.quote(_GIT_GLOB_EXCLUDE + form)} (every root at or below the working directory)"
    if flag is None:
        return (
            f"The flaggable glob `{glob}` has no fixed directory and holds a directory part, "
            f"which grep -r cannot exclude by name. Use `rg -g {shlex.quote(_NEGATION + form)}`, "
            "or search named files instead."
        )
    return (
        f"The flaggable glob `{glob}` has no fixed directory. Add `{flag}` to exclude it "
        "wherever this search reads, or search named files instead."
    )


def _remedy(
    glob: str,
    flagged: list[str],
    searched: list[str],
    cwd_components: list[str] | None,
    tool: str,
) -> str:
    """The exact change that would let this search through."""
    if not flagged:
        return _unrooted_remedy(glob, tool)
    directory = "/".join(flagged)
    if len(searched) >= len(flagged):
        return f"This search root is inside the flagged directory `{directory}`. Search a root outside it."
    relative = (
        "/".join(flagged[len(cwd_components) :])
        if cwd_components is not None and flagged[: len(cwd_components)] == cwd_components
        else None
    )
    if tool == _GREP_TOOL:
        # Unanchored, so it excludes wherever ripgrep anchors the glob (see _grep_tool_reaches).
        return (
            f"This Grep would read the flagged directory `{directory}`. Add "
            f'`glob: "!**/{flagged[-1]}/**"` to the Grep call to exclude it, or scope '
            "`path` to a subtree that does not contain it."
        )
    if tool == TOOL_GREP:
        flag: str | None = f"--exclude-dir={flagged[-1]}"
    elif tool == TOOL_RG:
        flag = f"-g '!{relative}/**'" if relative else f"-g '!{flagged[-1]}'"
    else:
        flag = f"':!{relative}'" if relative else None
    added = f"Add `{flag}` to exclude `{directory}`, or" if flag else "Search"
    return (
        f"This recursive search would read the flagged directory `{directory}`. "
        f"{added} name narrower roots that do not contain it."
    )
