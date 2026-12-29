"""Plan Number Helper Handler.

Prevents Claude from using broken bash commands to discover plan numbers.
Instead of letting Claude use commands like:
    ls -d CLAUDE/Plan/0* 2>/dev/null | sort -V | tail -1

Which are broken (wrong glob patterns, ignore Completed/, etc.), this handler
detects these attempts and injects the correct next plan number into context.

TERMINAL: a matched command is DENIED, not merely annotated. The handler is
tagged ``advisory`` because what it injects is guidance rather than a safety
veto, but that tag describes the CONTENT of the response, never its force -- it
must not be read as an inability to block, or the denials this handler issues
become inexplicable to whoever hits one.

Matching is deliberately scoped to what the shell will EXECUTE. For the
discovery rules, quoted literals are blanked first (see
``utils.quoted_spans.blank_shell_literal_spans``), so prose or a regex that
merely NAMES the plan directory is not mistaken for a scan of it. The ``mkdir``
rule does not blank them: it asks whether a creation exists at all, and
``bash -c "mkdir ..."`` is one (Plan 00408 Task 3.4).
"""

import os.path
import re
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.handlers.utils.plan_numbering import (
    PLAN_NUMBER_WIDTH,
    next_plan_number_for_target,
)
from claude_code_hooks_daemon.install.plan_workflow import MKPLAN_SCRIPT_NAME
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.command_evasion import remove_word_quoting
from claude_code_hooks_daemon.utils.command_position import (
    command_position_segments,
    command_position_view,
)
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to
from claude_code_hooks_daemon.utils.path_predicates import path_is_dir
from claude_code_hooks_daemon.utils.quoted_spans import blank_shell_literal_spans
from claude_code_hooks_daemon.utils.shell_expansion import (
    TooManyToEnumerateError,
    expand_braces,
)
from claude_code_hooks_daemon.utils.shell_segmentation import (
    is_wholly_inert_command,
    split_unquoted_spans,
    strip_inert_spans,
)

# Shell metacharacters that terminate one command and begin another. Used inside a
# NEGATED regex character class so a pattern anchored on `echo`/`printf` cannot run
# past the end of its own command into an unrelated one. A newline is a command
# separator just as much as `;`, `&` and `|` are, and must be listed explicitly:
# a negated class matches "\n" unless told otherwise.
_COMMAND_SEPARATORS: Final[str] = r";&|\n\r"

# The whitespace between a command NAME and its arguments, which is horizontal
# only. `\s` was used here and it matches a newline, so `echo\s+` stepped over
# the end of its own command before the negated class above could exclude
# anything -- an `echo` on one line borrowed a glob from the next line's
# unrelated command and denied it as plan-number discovery. A line continuation
# is not a counter-example: `\<newline>` is normalised away by
# `get_bash_command` before any pattern here sees it.
#
# Wrapped in an ATOMIC group (Plan 00466 N40 review 2 MA2): the class it
# precedes, `[^_COMMAND_SEPARATORS]*`, also allows space and tab, so the two
# quantifiers can claim the SAME run of whitespace. Left ordinary, the engine
# tries every way to split that run between them before giving up -- quadratic
# in its length; a 20,000-character quote run (blanked to whitespace) took
# over 2s. `(?>...)` commits the gap to everything it can take and never gives
# characters back, which is semantically identical here: the class right
# after it accepts space/tab too, so nothing that was reachable before is lost.
_ARGUMENT_GAP: Final[str] = r"(?>[ \t]+)"
# The text between an `echo`/`printf` and the path it echoes: any run of
# non-separator characters, where a whole substitution is one opaque unit and
# the start of one is never consumed as a plain character. A `$(...)` unit may
# hold one level of nested parentheses, which also covers arithmetic `$((...))`.
_ECHO_ARGUMENT_GAP: Final[str] = (
    r"(?:\$\((?:[^()]|\([^()]*\))*\)|`[^`]*`|[<>]\([^()]*\)"
    rf"|(?!\$\(|`|[<>]\()[^{_COMMAND_SEPARATORS}])*"
)

# A `-name` pattern carrying this many consecutive literal digits is naming ONE
# specific plan (e.g. `00036-*`), not sweeping for whichever plans happen to
# exist. A single digit is not enough: `0*` is the generic "any plan folder"
# glob that the discovery idiom uses.
_SPECIFIC_PLAN_NUMBER_DIGITS: Final[int] = 2

# The sort-and-truncate discovery idiom, named rather than inlined so the two
# halves of the rule read as one intent: order the listing, keep the last line.
_SORT_COMMAND: Final[str] = "sort"
_TRUNCATE_TO_LAST_PATTERN: Final[str] = r"tail\s+(-n\s*)?-?\d+"

# The hand-rolled plan-folder creation path (Plan 00234 Task 4.10). `mkdir`
# claims a number the moment the folder appears, but nothing records that claim
# until PLAN.md is written -- so a concurrent agent reading the git counter in
# between is handed the SAME number. `mkplan.bash` takes a lock and allocates
# atomically, so the gap is closed by redirecting to it rather than by adding
# bookkeeping to a path that was never synchronised.
_MKDIR_COMMAND: Final[str] = "mkdir"

# A redirection is not an operand, and its `&` is not a command separator:
# `mkdir 2>&1 <dir>` is one command. Both spellings are blanked before the
# command is cut into segments (ledger 00474 N179).
_REDIRECTION_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\d*>&\d+-?|&>>?[ \t]*(?!\()[^\s;&|<>]+|\d*>>?[ \t]*(?!\()[^\s;&|<>]+)"
)

# `cd <dir>` ahead of a `mkdir` re-roots its relative operands (ledger 00474
# N141). A `cd` that is not the whole segment is left alone.
_CD_SEGMENT_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(?:cd|pushd)\s+(?:--\s+)?(\S+)\s*$")
_MKDIR_WORD_RE: Final[re.Pattern[str]] = re.compile(rf"{_MKDIR_COMMAND}(?=\s|$)")


# A pipe at the end of a line: the pipeline goes on, though a newline follows.
_PIPE_AT_LINE_END: Final[re.Pattern[str]] = re.compile(r"\|[ \t]*\n\s*")
# The output of a whole `{ …; }`, `( … )`, loop, `if` or `case` piped on.
_PIPED_GROUP: Final[re.Pattern[str]] = re.compile(r"(?:[})]|\bdone|\bfi|\besac)\s*\|(?!\|)")
# `grep`, `egrep`… as a command word, not the `--grep` option of `git log`.
_GREP_COMMAND: Final[re.Pattern[str]] = re.compile(r"(?<![\w-])[ef]?grep\b")
#: What ends a statement. A single `|` does not: the pipeline is one statement.
_STATEMENT_ENDS: Final[tuple[str, ...]] = ("&&", "||", ";", "\n")


class PlanNumberHelperHandler(PreToolUseHandlerBase):
    """Detect bash commands attempting to discover plan numbers and provide correct answer."""

    stands_down_without = ("plan_workflow",)

    def __init__(self) -> None:
        """Initialize handler."""
        super().__init__(
            handler_id=HandlerID.PLAN_NUMBER_HELPER,
            priority=Priority.PLAN_NUMBER_HELPER,  # Run before markdown_organization (35)
            terminal=True,  # Block broken commands that return incorrect plan numbers
            # BLOCKING, not ADVISORY: this handler is already `terminal=True`
            # and denies a hand-rolled plan-folder mkdir. `_detect_behavior`
            # checks the advisory tag BEFORE falling back to the terminal flag,
            # so the ADVISORY tag actively overrode the truth the flag stated.
            tags=[HandlerTag.WORKFLOW, HandlerTag.BLOCKING, HandlerTag.PLANNING],
        )

        # Configuration attributes (set by registry after instantiation)
        self._workspace_root: Path = ProjectContext.project_root()
        self._track_plans_in_project: str | None = None  # Path to plan folder or None
        self._plan_workflow_docs: str | None = None  # Path to workflow doc or None

        self._rule_discovery = Rule(
            rule_id=RuleID.PLAN_NUMBER_DISCOVERY,
            blocked="a bash discovery scan (ls/find/sort+tail) for the next plan number",
            why="Misses subdirectories like Completed/ and disagrees across branches",
            fix="Use the printed next plan number, or the git counter directly",
            verbose=(
                "Folder scans miss plans archived in Completed/ (and other "
                "subdirectories), and different branches can disagree about "
                "which plans exist -- so a scan-derived number is not "
                "trustworthy. The daemon tracks the next plan number in a "
                "per-repo git config counter (hooksdaemon.latestPlanNumber) "
                "instead, which stays correct across branches."
            ),
        )
        self._rule_mkdir = Rule(
            rule_id=RuleID.PLAN_FOLDER_MKDIR,
            blocked="`mkdir <plan-dir>/NNNNN-name` (hand-creating a plan folder)",
            why="Claims a plan number the moment the folder appears, but "
            "nothing records the claim until PLAN.md is written",
            fix="Use the mkplan.bash scaffolder instead",
            verbose=(
                "The number is claimed the moment the folder appears, but "
                "nothing records the claim until PLAN.md is written. A "
                "concurrent agent reading the git counter in between is "
                "handed the SAME number, and nothing catches the collision "
                "until the commit gate -- by which point both folders exist.\n\n"
                "The scaffolder takes a lock, allocates atomically from "
                "hooksdaemon.latestPlanNumber, creates the folder, scaffolds "
                "PLAN.md and advances the counter -- so concurrent runs can "
                "never collide on a number."
            ),
        )
        self._formatter = RuleFormatter()

    def get_rules(self) -> list[Rule]:
        """Return the 2 Rule objects backing this handler's deny paths."""
        return [self._rule_discovery, self._rule_mkdir]

    def _render(self, rule: Rule, hook_input: dict[str, Any]) -> str:
        """Render `rule` via the verbose-first/terse-after disclosure ladder.

        Keyed on (transcript_path, rule_id) via the shared DisclosureTracker
        (Plan 00116, Decision G). A missing transcript_path fails toward
        verbose every time (no key to track against).
        """
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure

        if transcript_path and tracker.was_disclosed(transcript_path, rule.rule_id):
            return self._formatter.terse(rule)

        if transcript_path:
            tracker.mark_disclosed(transcript_path, rule.rule_id)
        return self._formatter.verbose(rule)

    def _new_plan_folder_in_mkdir(self, command: str) -> str | None:
        """The plan folder a ``mkdir`` in ``command`` would CREATE, else ``None``.

        Narrow on purpose -- five conditions must all hold, and each one rules
        out a legitimate command that looks superficially the same:

        * the path is a direct ``NNNNN-name`` child of the configured plan dir,
          so ``mkdir -p CLAUDE/Plan/Completed`` (an archive directory) is not it;
        * the ``mkdir`` is not inside a heredoc body, which is written rather
          than executed;
        * the folder does NOT already exist, so ``mkdir -p <plan>/JOURNAL`` --
          adding a journal to a plan that exists -- is not it, and neither is a
          ``-p`` re-create of a folder already on disk;
        * the target resolves INSIDE the workspace, because the counter being
          protected is per-repo and acceptance-test setup commands build
          plan-shaped fixture trees under /tmp;
        * ``mkplan.bash`` is deployed, because denying the only available
          creation path would leave the agent unable to create a plan at all
          and would name a script that is not there.
        """
        plan_dir = self._track_plans_in_project
        if plan_dir is None or _MKDIR_COMMAND not in command:
            return None

        # Blank what the shell will not execute, and ONLY that: a heredoc body
        # nothing on its line can run, and a `-m`/`-F` message value. Scoping
        # matters -- exempting the whole command because a heredoc appears
        # anywhere in it is an evasion, since appending a throwaway heredoc
        # would then wave the creation through.
        #
        # Quoted literals are NOT blanked, which is a correction (Plan 00408
        # Task 3.4, the shape Plan 00407 N12 fixed in both sibling guards): the
        # shell executes the argument of `bash -c "mkdir ..."`, so blanking it
        # decided that no mkdir EXISTED. In-word quoting is removed instead, as
        # bash removes it, so `mkdir "<plan-dir>/NNNNN-x"` names the folder.
        # A WHOLE command that is one bare `echo`/`printf`/`:`/`true`, which
        # nothing can make run, creates nothing: those heads never execute their
        # text (Plan 00408 Task 3.3). The discovery rules do not get this
        # exemption, because `echo CLAUDE/Plan/0*` expands the glob and IS the
        # scan.
        if is_wholly_inert_command(command):
            return None
        scannable = remove_word_quoting(strip_inert_spans(command))

        for candidate in self._mkdir_plan_folder_candidates(scannable, plan_dir):
            if self._candidate_is_new_folder(candidate, plan_dir):
                return candidate
        return None

    @staticmethod
    def _mkdir_plan_folder_candidates(scannable: str, plan_dir: str) -> list[str]:
        """Every ``<plan-dir>/NNNNN-name`` spelling a ``mkdir`` operand can take.

        An operand is read as bash reads it: a redirection is not an operand
        (ledger 00474 N179), a brace list is several (N186), and a relative
        operand after ``cd <dir>`` is also read from that directory (N141). The
        operand as written is always a candidate too, so a ``cd`` only ever
        ADDS spellings.
        """
        folder = re.compile(
            rf"[^\s\"']*{re.escape(plan_dir)}/\d{{1,{PLAN_NUMBER_WIDTH}}}-[^\s/\"']+"
        )
        candidates: list[str] = []
        cwd: str | None = None
        for segment in re.split(f"[{_COMMAND_SEPARATORS}]", _REDIRECTION_RE.sub(" ", scannable)):
            cd_match = _CD_SEGMENT_RE.match(segment)
            if cd_match is not None:
                cwd = cd_match.group(1)
                continue
            mkdir_match = _MKDIR_WORD_RE.search(segment)
            if mkdir_match is None:
                continue
            for operand in segment[mkdir_match.end() :].split():
                try:
                    spellings = expand_braces(operand)
                except TooManyToEnumerateError:
                    # Cannot rule a plan folder out, so a plan-dir operand is one.
                    if plan_dir in operand:
                        candidates.append(operand)
                    continue
                for spelling in spellings:
                    rooted = [spelling]
                    if cwd is not None and not spelling.startswith("/"):
                        rooted.append(os.path.normpath(f"{cwd}/{spelling}"))
                    for path in rooted:
                        found = folder.search(path)
                        if found is not None:
                            candidates.append(found.group(0))
        return candidates

    def _candidate_is_new_folder(self, candidate: str, plan_dir: str) -> bool:
        """Whether creating ``candidate`` would claim a number the scaffolder must allocate."""
        # An ABSOLUTE candidate replaces the base under pathlib's `/`, so this
        # single expression resolves both the relative and absolute spellings.
        # `normpath` is then required, not cosmetic: pathlib joins LEXICALLY and
        # keeps `..` as a literal segment, so `workspace/../sibling/...` still
        # tests as "inside the workspace" and a plan folder in a neighbouring
        # checkout would be denied with THIS project's scaffolder named as the
        # remedy. Purely lexical (no filesystem, no symlink resolution), which
        # is what the containment question actually needs.
        target = Path(os.path.normpath(self._workspace_root / candidate))
        if not path_is_relative_to(target, self._workspace_root):
            return False
        # A folder that is already there makes this a `-p` re-create, which is
        # allowed. A folder the daemon cannot STAT is not known to be there, so
        # answering True would stand the redirect down for exactly the paths it
        # can see least about.
        if path_is_dir(target, unreadable_means=False):
            return False
        # eacces-safe-exempt: the deployed scaffolder under the CONFIGURED plan
        # directory. Both halves are daemon config, not the mkdir target above.
        return (self._workspace_root / plan_dir / MKPLAN_SCRIPT_NAME).exists()

    def _deny_hand_rolled_creation(
        self, plan_folder: str, hook_input: dict[str, Any]
    ) -> GatingResult:
        """Redirect a hand-rolled plan-folder creation to the scaffolder."""
        folder_name = plan_folder.rsplit("/", 1)[-1]
        name_match = re.match(rf"\d{{1,{PLAN_NUMBER_WIDTH}}}-(.+)$", folder_name)
        kebab_name = name_match.group(1) if name_match else folder_name

        message = self._render(self._rule_mkdir, hook_input)
        # The exact command and scaffolder invocation are invocation-specific
        # and always shown, regardless of disclosure state.
        message += (
            f"\n\nCommand: `{_MKDIR_COMMAND} {plan_folder}`\n\n"
            f'    {self._track_plans_in_project}/{MKPLAN_SCRIPT_NAME} "{kebab_name}"\n\n'
            "It prints the new folder path on stdout. You still add the README "
            "index row yourself."
        )
        return GatingResult(decision=Decision.DENY, reason=message, rule=self._rule_mkdir.rule_id)

    @staticmethod
    def _without_inside_plan_paths(text: str, plan_dir: str) -> str:
        """Replace every path inside a numbered plan folder with a placeholder.

        ``<plan-dir>/NNNNN-name`` and anything beneath it (also under an archive
        directory such as ``Completed/``) names one plan, so it carries no
        information about which numbers exist. A path that climbs out with a
        ``..`` segment is left alone: it can reach the plan root again.
        """
        inside = re.compile(
            rf"{re.escape(plan_dir)}/(?:[A-Za-z][\w-]*/)?\d{{1,{PLAN_NUMBER_WIDTH}}}-"
            r"[^\s;&|<>\"'()]*"
        )

        def _replace(match: re.Match[str]) -> str:
            if ".." in match.group(0).split("/"):
                return match.group(0)
            return "<inside-plan-folder>"

        return inside.sub(_replace, text)

    @staticmethod
    def _extracts_latest(command: str) -> bool:
        """True when the command reduces its output to the single highest entry.

        This is the signature of "what is the next plan number?" -- sorting the
        folder list and taking the last one. It is what the git counter exists
        to replace, so it stays blocked regardless of how thorough the scan
        feeding it happens to be.
        """
        return bool(re.search(r"tail\s+(-n\s*)?-?\d+", command))

    @staticmethod
    def _ls_globs_plan_folders(segment: str, plan_dir: str, extracts_latest: bool) -> bool:
        """True when an ``ls`` segment lists the plan FOLDERS by a number-agnostic glob.

        ``ls CLAUDE/Plan/*``, ``ls CLAUDE/Plan/0*`` and ``ls CLAUDE/Plan/[0-9]*``
        print the folder names, which is how a next number gets read off. Two
        shapes of the same glob do not:

        * a glob naming a specific plan (``*464*``, ``00464-*``) is a lookup;
        * a glob followed by a path (``*/PLAN.md``) lists files INSIDE the
          plans, unless the command also reduces its output to the last entry.
        """
        ls_at = re.search(r"\bls\s", segment)
        if ls_at is None:
            return False
        for match in re.finditer(
            rf"{re.escape(plan_dir)}/([^\s/]*)(/\S*)?", segment[ls_at.end() :]
        ):
            glob, rest = match.group(1), match.group(2) or ""
            if not re.match(r"\*|0\*|\[0-9\]", glob):
                continue
            if re.search(r"\d{2,}", re.sub(r"\[[^\]]*\]", "", glob)):
                continue
            if rest.strip("/") and not extracts_latest:
                continue
            return True
        return False

    @staticmethod
    def _sweeps_the_plan_directory(command: str, plan_dir: str) -> bool:
        """True when the command references the plan dir as a DIRECTORY TO LIST.

        A reference that names one specific plan -- ``CLAUDE/Plan/00163-x`` --
        is not a sweep, so a command operating inside a known plan folder does
        not arm the sort-and-truncate rule. The discovery globs ``0*`` and
        ``[0-9]*`` carry fewer than ``_SPECIFIC_PLAN_NUMBER_DIGITS`` literal
        digits, so they are still treated as sweeps.

        Args:
            command: The command text, already stripped of quoted literals.
            plan_dir: Configured plan directory, relative to the workspace.

        Returns:
            True when at least one reference to the plan dir is not a specific
            plan folder.
        """
        if plan_dir not in command:
            return False

        specific_reference = rf"{re.escape(plan_dir)}/\d{{{_SPECIFIC_PLAN_NUMBER_DIGITS},}}"
        without_specific_references = re.sub(specific_reference, "", command)
        return plan_dir in without_specific_references

    @staticmethod
    def _is_git_commit_message_mentioning_plans(command: str, plan_dir: str) -> bool:
        """True when every plan-dir mention sits inside a `git commit` message.

        A commit message is text. It lists nothing, expands no glob and reaches
        no filesystem, so a message that DESCRIBES a plan-directory scan is not
        one (ledger 00413 N7b). Without this, recording why a scan was denied
        is itself denied.

        Anchors on the LAST mention rather than the first. `sed_blocker`'s
        equivalent uses the first, which is safe there only because its trigger
        word is rare in prose; here the plan directory appears in exactly the
        messages this exemption exists to allow, so a first-match anchor would
        let `git commit -m '...<dir>...' && ls <dir>/*` through. Requiring the
        last mention to be inside the message means EVERY mention AFTER
        `git commit` is -- but a mention BEFORE it is a different command
        entirely, so the FIRST mention must also sit inside the message: a
        real scan preceding `git commit`, followed by a message that merely
        DESCRIBES the plan dir, must not be excused by the description.

        A separator between `git commit` and the mention means the mention
        belongs to a chained command, not to the message.
        """
        git_match = re.search(r"\bgit\s+commit\b", command)
        if not git_match:
            return False

        first_mention = command.find(plan_dir)
        if first_mention < git_match.start():
            return False

        last_mention = command.rfind(plan_dir)
        text_between = command[git_match.start() : last_mention]
        return re.search(f"[{_COMMAND_SEPARATORS}]", text_between) is None

    @staticmethod
    def _covers_archive_subdirectories(command: str, plan_dir: str) -> bool:
        """True when the command demonstrably reaches the plan dir's archives.

        Two shapes qualify:

        1. An explicit path into a NAMED subdirectory of the plan dir --
           ``CLAUDE/Plan/Completed/...``. The check is for a letter rather than
           the literal names ``Completed``/``Cancelled`` because the archive
           directory names are configurable; a numbered plan folder always
           starts with a digit, so "letter follows the plan dir" cleanly
           separates a named subdirectory from a specific plan. The segment
           must then END (at a slash, whitespace, or the end of the string) so
           that a letter-led FILE in the plan root -- ``CLAUDE/Plan/README.md``
           -- cannot masquerade as a subdirectory and exempt a compound command
           whose other half really is a discovery scan.
        2. A ``find`` rooted at the plan dir whose ``-name`` pattern is not a
           generic plan-number sweep -- either it names ONE specific plan
           (``00036-*``) or it is not about plan numbers at all (``PLAN.md``).
           A bare ``find`` with no ``-name``, or one globbing ``0*`` /
           ``[0-9]*``, stays ambiguous: an agent hunting the next number
           plausibly runs exactly that and reads the tail of the output, so it
           is left to the handler's normal detection.
        """
        # An optional `(` admits a regex ALTERNATION naming the archive dirs --
        # `CLAUDE/Plan/(Completed/|Cancelled/)` -- which reaches them just as
        # plainly as a literal path does. Without it the very command that
        # enumerates both archives is denied with a reason claiming it "misses
        # subdirectories like Completed/", which is untrue of that command.
        # The trailing anchor is unchanged, so a letter-led FILE in the plan
        # root (`CLAUDE/Plan/README.md`) still does not qualify.
        if re.search(rf"{re.escape(plan_dir)}/\(?[A-Za-z][\w-]*(/|\s|$)", command):
            return True

        if not re.search(rf"find\s+{re.escape(plan_dir)}/?(\s|$)", command):
            return False

        name_pattern = re.search(r"-name\s+['\"]?([^'\"\s]+)", command)
        if name_pattern is None:
            return False

        target = name_pattern.group(1)
        if re.search(rf"\d{{{_SPECIFIC_PLAN_NUMBER_DIGITS},}}", target):
            return True
        # No digit and no digit character-class => not a plan-number search.
        return not re.search(r"\d|\[0-9\]", target)

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Match bash commands attempting to discover plan numbers.

        Args:
            hook_input: Hook input data

        Returns:
            True if this is a bash command trying to discover plan numbers
        """
        # Only active when planning mode is enabled
        if not self._track_plans_in_project:
            return False

        # Read through `get_bash_command` rather than off `tool_input` directly:
        # it returns None for a non-Bash tool AND normalises line continuations
        # at the daemon's single entry point. Reading the raw string meant
        # `echo \<newline>CLAUDE/Plan/0*` -- ONE command that really does expand
        # the glob -- reached every rule here in a shape none of them matched.
        command = get_bash_command(hook_input)
        if not command:
            return False

        # A copy with non-executing quoted literals blanked, used ONLY by the
        # two rules that would otherwise read a literal as shell syntax: the
        # echo/printf glob rule (a single-quoted grep regex `[0-9]` is not a
        # glob) and the sort-and-truncate rule (an `echo` of English prose is
        # not a directory scan).
        #
        # Deliberately NOT applied to every rule. This handler inspects quoted
        # arguments on purpose elsewhere -- the numeric grep pattern in
        # `ls CLAUDE/Plan | grep '[0-9]'`, and the `-name "00036-*"` that tells
        # a targeted find from a sweep. Blanking those blinds rules that are
        # working correctly, so the exemption is placed where a misread costs a
        # false positive and withheld where a literal IS the signal.
        #
        # A quoted heredoc body is written, not run, so it is dropped first.
        executable_text = blank_shell_literal_spans(strip_inert_spans(command))
        # What the shell would run as COMMANDS: the arguments of a data head
        # (`echo`, `printf`, `grep`) are blanked unless its output feeds an
        # executor or an expansion could run it. Used by the `ls`/`find`/`grep`
        # rules; the `echo`/`printf` glob rule needs the arguments, so it reads
        # `executable_text` instead.
        position_text = command_position_view(command)

        # Get the plan directory path (relative to workspace)
        plan_dir = self._track_plans_in_project

        # CREATION, not discovery. `mkdir CLAUDE/Plan/NNNNN-name` does not ask
        # for a number, it CLAIMS one -- unsynchronised, and unrecorded until
        # PLAN.md lands. Checked FIRST, before every discovery exemption below:
        # a `| wc`, a mention of `Completed/` or a trailing comment excuses a
        # SCAN, and says nothing about whether the same command also creates a
        # folder (ledger 00474 N141).
        if self._new_plan_folder_in_mkdir(command) is not None:
            return True

        # A path INSIDE one numbered plan folder names that plan; it is not a
        # listing of the plan root. Every discovery rule below judges the
        # command with such paths removed, so `ls <dir>/00554-x/JOURNAL/` next
        # to an unrelated `grep '[0-9]'` is not read as a scan (GitHub #151).
        command = self._without_inside_plan_paths(command, plan_dir)
        executable_text = self._without_inside_plan_paths(executable_text, plan_dir)
        position_text = self._without_inside_plan_paths(position_text, plan_dir)

        # A command piped to `wc` COUNTS lines/words/bytes; it can never be
        # part of a "find the latest/highest plan number" idiom (which needs
        # sort+tail or similar to extract ONE value, not a count). A count
        # of how many plans exist (e.g. for a statistics line) is a
        # different, legitimate operation this handler must not misfire on,
        # regardless of which other discovery-shaped pattern it also matches.
        if plan_dir in command and re.search(r"\|\s*wc\b", command):
            return False

        # RECONCILIATION, not discovery. This handler's whole justification --
        # stated verbatim in its own deny reason -- is that a folder scan
        # "misses subdirectories like Completed/". A command that demonstrably
        # DOES reach those subdirectories cannot be denied on that ground
        # without telling the caller something untrue about their own command.
        #
        # The carve-out is deliberately narrow: it applies only while the
        # command is NOT also extracting a single highest value. Auditing which
        # numbers exist (statistics, collision hunting, absent-number
        # reconciliation) is a different operation from asking "what is the next
        # number", and only the latter is what the git counter replaces --
        # folder scans still disagree across branches, so the discovery idiom
        # stays blocked even when it happens to cover the archives.
        if self._covers_archive_subdirectories(command, plan_dir) and not self._extracts_latest(
            command
        ):
            return False

        # A COMMIT MESSAGE, not a scan (ledger 00413 N7b). A `git commit`
        # message describing a scan cannot perform one, and a ledger entry
        # about this handler's own deny must quote the command that was denied
        # -- so without this, the handler blocks writing down the defect it
        # just raised. `sed_blocker` ships the same exemption (its exemption 2)
        # and is the precedent.
        #
        # It anchors on the LAST occurrence, NOT the first as sed_blocker does.
        # Anchoring on the first would let a message that mentions the plan
        # directory carry a real scan chained after it
        # (`git commit -m 'why ls <dir>/* is blocked' && ls <dir>/*`) straight
        # through. Requiring every occurrence to sit inside the message closes
        # that, at the cost of nothing a caller legitimately wants.
        if self._is_git_commit_message_mentioning_plans(command, plan_dir):
            return False

        # Pattern detection: Commands trying to discover plan numbers
        # These patterns indicate Claude is trying to find the latest plan

        # 1. ls with glob patterns on plan directory, judged one command at a
        # time in command position (ledger 00466 N65, 00474 N298): a listing of
        # one named plan, or of files INSIDE every plan, derives no number, and
        # quoted text an `echo`/`printf` merely prints runs no `ls` at all.
        for segment in command_position_segments(command):
            if self._ls_globs_plan_folders(segment, plan_dir, self._extracts_latest(command)):
                return True

        # 2. find commands on the plan directory ITSELF (discovery), NOT a find scoped to a
        # specific numbered plan folder. The trailing `/?(\s|$)` anchors the path token to
        # END at the plan dir (optionally with a slash): it matches `find CLAUDE/Plan`,
        # `find CLAUDE/Plan/ -name ...`, `find CLAUDE/Plan -maxdepth 1`, but NOT
        # `find CLAUDE/Plan/00135-feature ...` (a find operating on a known plan folder).
        find_patterns = [
            rf"find\s+{re.escape(plan_dir)}/?(\s|$)",
        ]

        for pattern in find_patterns:
            if re.search(pattern, position_text):
                return True

        # 3. Glob expansion (echo, printf with plan directory globs)
        # Match patterns like: echo CLAUDE/Plan/0*, echo CLAUDE/Plan/*, echo CLAUDE/Plan/[0-9]*
        # Use _COMMAND_SEPARATORS instead of .* to avoid matching across command separators,
        # which would cause false positives when echo and CLAUDE/Plan appear in different
        # subcommands. A NEWLINE separates commands exactly as `;`/`&`/`|` do, so it belongs
        # in the class too — a negated class matches "\n" by default, which previously let an
        # `echo` on one line reach forward and borrow a glob character from an unrelated
        # command on the next line.
        # The referenced path segment MUST contain a real glob metacharacter (*, [, ?) — a bare
        # digit is NOT enough, otherwise `echo CLAUDE/Plan/00135-feature/PLAN.md` (a reference to
        # a specific numbered folder) would falsely match as a discovery glob.
        # The gap after the command name is `_ARGUMENT_GAP`, not `\s+`: `\s`
        # matches a newline, which would step past the end of this command
        # before the negated class below excluded anything.
        #
        # The gap steps OVER a whole substitution (`$(...)`, backticks, `<(...)`)
        # but never into it: a glob inside belongs to the inner command, which
        # the other rules judge (GitHub #198). A glob opening with a full plan
        # number (`00001*`) names one plan, as it does for the `ls` rule.
        glob_patterns = [
            rf"echo{_ARGUMENT_GAP}{_ECHO_ARGUMENT_GAP}{re.escape(plan_dir)}"
            rf"/(?!\d{{{PLAN_NUMBER_WIDTH}}})[^\s{_COMMAND_SEPARATORS}]*[\*\[?]",  # echo glob
            rf"printf{_ARGUMENT_GAP}{_ECHO_ARGUMENT_GAP}{re.escape(plan_dir)}"
            rf"/(?!\d{{{PLAN_NUMBER_WIDTH}}})[^\s{_COMMAND_SEPARATORS}]*[\*\[?]",  # printf glob
        ]

        for pattern in glob_patterns:
            if re.search(pattern, executable_text):
                return True

        # 4. Sort-and-truncate over a listing OF THE PLAN DIRECTORY.
        #
        # The reduction must consume a listing of the directory itself. Mere
        # co-occurrence is not enough: this rule once required only that the
        # plan dir, `sort` and `tail` each appear somewhere in the string, which
        # fires on text that is not a command at all and on a command scoped to
        # ONE named plan. Both are legitimate:
        #
        #   git ls-files CLAUDE/Plan/00163-x/JOURNAL | sort | tail -1
        #
        # reads the newest journal day-file of a KNOWN plan -- the operation the
        # plan-workflow guidance recommends -- and discovers no plan number.
        #
        # So a reference that names a specific plan (two or more literal digits
        # after the plan dir) does not arm this rule. `CLAUDE/Plan/0*` and
        # `CLAUDE/Plan/[0-9]*` carry at most one literal digit before their glob
        # metacharacter, so the real discovery idiom still arms it.
        if _SORT_COMMAND in executable_text and self._sweeps_the_plan_directory(
            executable_text, plan_dir
        ):
            if re.search(_TRUNCATE_TO_LAST_PATTERN, executable_text):
                return True

        # 5. ls on plan directory piped to grep with number patterns
        # This catches: ls CLAUDE/Plan/ | grep -E '^[0-9]+' or similar
        return self._listing_filtered_for_numbers(command, plan_dir)

    @staticmethod
    def _listing_filtered_for_numbers(command: str, plan_dir: str) -> bool:
        """Whether one statement lists the plan directory and filters it with a number pattern.

        Each statement is judged on its own (GitHub #1120): an ``ls`` of a scratch file, a
        ``git show`` limited to the plan directory and a ``git log --grep`` with a digit
        class have nothing to do with each other. The body of a group whose output is piped
        on feeds that pipe, so such a command is judged whole.
        """
        command = _PIPE_AT_LINE_END.sub("| ", command)
        if _PIPED_GROUP.search(command_position_view(command)):
            statements = [command]
        else:
            statements = [
                command[start:end] for start, end in split_unquoted_spans(command, _STATEMENT_ENDS)
            ]
        return any(
            re.search(rf"ls\s+.*{re.escape(plan_dir)}", position) is not None
            and _GREP_COMMAND.search(position) is not None
            and re.search(r"grep.*['\"]?\^?\[?0-9\]?", statement) is not None
            for statement in statements
            for position in (command_position_view(statement),)
        )

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Block broken command and provide correct next plan number.

        Args:
            hook_input: Hook input data

        Returns:
            GatingResult with DENY decision and helpful reason
        """
        # Precondition: matches() ensures _track_plans_in_project is not None
        assert self._track_plans_in_project is not None, "Handler called without matches check"

        # A hand-rolled creation needs the scaffolder, not a number: handing back
        # "the next number is N" would answer a question that was not asked and
        # leave the caller on the very path that loses the allocation.
        # Same reader as `matches()` on purpose: a `handle()` that judged a
        # different string from the one that matched could disagree with it.
        command = get_bash_command(hook_input) or ""
        hand_rolled_folder = self._new_plan_folder_in_mkdir(command)
        if hand_rolled_folder is not None:
            return self._deny_hand_rolled_creation(hand_rolled_folder, hook_input)

        # Get next plan number (git-anchored: per-repo counter, trusted when
        # present, bootstrapped from a filesystem scan when absent).
        message = self._render(self._rule_discovery, hook_input)

        try:
            plan_base = self._workspace_root / self._track_plans_in_project
            next_number = next_plan_number_for_target(
                plan_base, self._track_plans_in_project, self._workspace_root
            )

            # The next plan number is invocation-specific and is always shown,
            # regardless of disclosure state -- it is the concrete answer, not
            # teaching content.
            message += f"\n\nNext plan number is {next_number}. Use this instead of bash commands to discover plan numbers."

            # LOOKING FOR A PLAN, not for a number (ledger 00413 N7). The
            # number above answers only one of the two questions a scan of
            # this directory is asked. Without naming the finder, a caller who
            # wanted "where is the Jobs plan" is told the next number -- an
            # answer to a question they did not ask -- and routes around the
            # guard with an equally partial glob.
            message += (
                "\n\nLooking for an EXISTING plan rather than the next number?"
                f"\n  {daemon_cli_command_for_docs('find-plan')} <number|name|words>"
                "\nIt searches the archives too, which is exactly what a folder"
                " scan misses."
            )

            # Add workflow docs reference if configured
            if self._plan_workflow_docs:
                workflow_path = self._workspace_root / self._plan_workflow_docs
                # eacces-safe-exempt: a configured docs path under the
                # workspace root, used only to decide whether to cite it.
                if workflow_path.exists():
                    message += (
                        f"\n📖 See `{self._plan_workflow_docs}` for plan structure and conventions."
                    )

            return GatingResult(
                decision=Decision.DENY, reason=message, rule=self._rule_discovery.rule_id
            )

        except Exception as e:
            # Gracefully handle errors - still block the broken command
            message += f"\n\n⚠️ Could not determine next plan number ({e}). Starting from 00001 if this is a new project."

            return GatingResult(
                decision=Decision.DENY, reason=message, rule=self._rule_discovery.rule_id
            )

    def get_claude_md(self) -> str | None:
        return (
            "## plan_number_helper — use `mkplan.bash` to create a plan\n\n"
            "**Before creating one, check nothing already covers it.** Dispatch the "
            "`hooks-daemon-plan-dedupe-scout` agent with a sentence describing the "
            "intended work; it "
            "reads the still-live plans and names any that already cover it, so you can "
            "merge or supersede instead of filing alongside. This is a SUGGESTION — it "
            "never blocks, it is a judgement call rather than a rule, and it can be "
            "wrong. It is worth the few seconds because the alternative failure is "
            "expensive and silent: a duplicate plan is usually discovered only after an "
            "agent has spent a lot of context re-deriving conclusions that already "
            "existed on disk.\n\n"
            "**Check its count against one you did not get from it.** The report "
            "carries a `Checked N live plans.` line, and the agent can only reconcile "
            "that against its own enumeration — which is no check at all when the "
            "enumeration is what went wrong. Measured on this agent: 34, then 32, then "
            "17 plans reported for the same unchanged tree of 34. So state the number "
            "of plan folders in the plan root when you dispatch it (`mkplan.bash` "
            "prints it for you), and when the report's N disagrees, re-dispatch rather "
            "than act on the verdict — a scout that read a different tree has not "
            "answered your question.\n\n"
            "**To create a new plan, run the deployed scaffolding script:**\n\n"
            "```\n"
            'CLAUDE/Plan/mkplan.bash "descriptive-kebab-name"\n'
            "```\n\n"
            "**Hand-creating the folder is BLOCKED.** `mkdir <plan-dir>/NNNNN-name` "
            "is denied when the scaffolder is deployed: `mkdir` claims a number the "
            "moment the folder appears, but nothing records the claim until PLAN.md "
            "is written, so a concurrent agent reading the counter in between gets the "
            "SAME number and the collision surfaces only at the commit gate. This is "
            "narrow — `mkdir <plan-dir>/Completed`, a `JOURNAL/` inside a plan that "
            "already exists, and a `-p` re-create of an existing folder are all "
            "allowed, as is any path outside this workspace.\n\n"
            "(Use the project's configured plan directory if it is not `CLAUDE/Plan/`.) "
            "The script takes a lock, reads the same authoritative git counter "
            "(`hooksdaemon.latestPlanNumber`), assigns the next number atomically, creates the "
            "`NNNNN-name/` folder, scaffolds `PLAN.md`, and advances the counter — so concurrent "
            "runs can never collide on a number. It prints the new folder path on stdout. "
            "You still add the README index row yourself (the script reminds you).\n\n"
            "**If you only need the *number* (not a folder)**, read the counter, then take the higher of "
            "the counter and the highest plan on disk — this is the fallback, not the primary "
            "path:\n\n"
            "```\n"
            "git config --local hooksdaemon.latestPlanNumber\n"
            "```\n\n"
            "Take the higher of the counter and the highest plan number on disk (`Completed/` "
            "included), then add 1 (zero-pad to 5 digits, e.g. highest `117` → next plan "
            "`00118`). The counter is per clone, so on its own it lags a plan made in another "
            "clone; `mkplan.bash` and the daemon both take that higher value.\n\n"
            "**Do NOT** scan `CLAUDE/Plan/` with `ls`/`find`/glob pipelines to discover the "
            "next number. Folder scans miss plans in `Completed/` and other subdirectories, "
            "and disagree across branches. The folder scan is only used to bootstrap the "
            "counter when the git key is unset (which `mkplan.bash` and the daemon both handle). "
            "Listing a path INSIDE one numbered plan folder (`CLAUDE/Plan/00554-x/JOURNAL/`) "
            "names a single plan, is not a number discovery, and is allowed.\n\n"
            "**To FIND an existing plan** — a different question from the next "
            "number, and the one a folder scan is usually reaching for:\n\n"
            "```\n"
            f"{daemon_cli_command_for_docs('find-plan')} 412\n"
            f'{daemon_cli_command_for_docs("find-plan")} "jobs"\n'
            "```\n\n"
            "It searches the WHOLE tree including `Completed/`, which is "
            "precisely what a folder scan misses, and prints each plan's "
            "number, status and path."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for Plan Number Helper."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="Block broken plan number discovery",
                command="ls -d CLAUDE/Plan/0* 2>/dev/null | sort -V | tail -1",
                dispatch_as_bash=True,
                description="Blocks broken bash commands that try to discover plan numbers and provides correct next number",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", r"plan number"],
                safety_notes="Handler blocks broken command and provides correct plan number instead.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Block hand-creating a plan folder with mkdir",
                command="mkdir -p CLAUDE/Plan/99999-acceptance-probe",
                dispatch_as_bash=True,
                description=(
                    "`mkdir` claims a plan number without recording it, so a "
                    "concurrent agent reading the git counter is handed the same "
                    "number. The block redirects to mkplan.bash, which takes a "
                    "lock and allocates atomically (Plan 00234 Task 4.10)."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", r"mkplan\.bash"],
                safety_notes=(
                    "Denied before execution, so no folder is created. The number "
                    "is deliberately outside any real plan range."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Allow mkdir of a plan archive directory",
                command="mkdir -p CLAUDE/Plan/Completed",
                dispatch_as_bash=True,
                description=(
                    "The creation block is narrow: an archive directory is not a "
                    "numbered plan folder and must not be denied."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Idempotent mkdir of a directory that already exists.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Allow counting plans with wc (not number discovery)",
                command="find CLAUDE/Plan -maxdepth 1 -type d -name '[0-9]*' | wc -l",
                dispatch_as_bash=True,
                description=(
                    "A count of how many plans exist (e.g. for a statistics "
                    "line) is not an attempt to discover the NEXT plan number "
                    "and must NOT be blocked — 'wc' counts, it never extracts "
                    "a single latest value. Regression test for a dogfooding "
                    "false positive (Plan 00200)."
                ),
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Read-only count of tracked directories",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
