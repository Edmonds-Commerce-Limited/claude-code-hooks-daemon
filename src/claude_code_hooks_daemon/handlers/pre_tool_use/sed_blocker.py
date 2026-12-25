"""SedBlockerHandler - blocks sed command usage to prevent file destruction."""

import re
from typing import Any

from claude_code_hooks_daemon.constants import (
    HandlerID,
    HandlerTag,
    HookInputField,
    Priority,
    ToolName,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import (
    get_bash_command,
    get_file_content,
    get_file_path,
    scan_bash_write_destinations,
)
from claude_code_hooks_daemon.utils.command_evasion import GIT_INVOCATION, RESERVED_WORD_PREFIX
from claude_code_hooks_daemon.utils.command_position import SEGMENT_SEPARATORS
from claude_code_hooks_daemon.utils.message_sink import only_posts_literal_text
from claude_code_hooks_daemon.utils.scratch_dir import acceptance_path
from claude_code_hooks_daemon.utils.shell_segmentation import (
    UnplaceableSubstitutionError,
    blank_leading_cd_operand,
    split_unquoted_spans,
    strip_never_run_heredoc_bodies,
    strip_quoted_heredoc_bodies,
    substitution_inner_spans,
)

#: Acceptance subdirectory for this handler's acceptance-test fixtures.
_FIXTURE_DIR = "acceptance-test-sed"

# Shared teaching content for the SINGLE deny concept this handler enforces
# (Plan 00116: sed_blocker collapses to one Rule -- every matched shape is the
# same "sed can modify files" violation, just reached via Bash or Write).
# Preserves the pre-migration count-driven ladder's richest ("verbose") prose
# verbatim, minus the invocation-specific `Command:`/`Script:` interpolation a
# static Rule.verbose cannot carry (Plan 00116 Migration Pattern).
_SED_VERBOSE_CONTENT = (
    "sed is FORBIDDEN - causes large-scale file corruption.\n\n"
    "WHY BANNED:\n"
    "  \u2022 Claude gets sed syntax wrong regularly\n"
    "  \u2022 Single error destroys hundreds of files\n"
    "  \u2022 In-place editing is irreversible\n\n"
    "\u2705 USE PARALLEL HAIKU AGENTS:\n"
    "  1. List files to update\n"
    "  2. Dispatch haiku agents (one per file)\n"
    "  3. Use Edit tool (safe, atomic, git-trackable)\n\n"
    "EXAMPLE:\n"
    "  Bad:  find . -name \"*.ts\" -exec sed -i 's/foo/bar/g' {} \\;\n"
    "  Good: Dispatch 10 haiku agents with Edit tool"
)


class SedBlockingMode:
    """Blocking mode options for SedBlockerHandler.

    Controls which tool invocations trigger the sed block:

    STRICT (default):
        Block both Bash direct invocation and Write tool creating shell scripts with sed.
        Safest option - prevents any sed from being written or executed.

    DIRECT_INVOCATION_ONLY:
        Only block Bash tool direct invocation of sed.
        Allows Write tool to create shell scripts that contain sed commands.
        Use when scripts that wrap sed are acceptable, but direct Claude sed calls are not.
    """

    STRICT = "strict"
    DIRECT_INVOCATION_ONLY = "direct_invocation_only"


# Command separators that introduce a NEW, separate command (NOT a pure pipe stage).
# When sed appears as a command head after one of these, it is being executed as its
# own command and can modify files on disk.
_SEPARATOR_BEFORE_NEW_COMMAND = ";|&&|\\|\\|"

# Detects sed being EXECUTED as a command head: at the very start of the command, or
# immediately after a command separator (;, &&, ||), past any shell reserved words
# (`then sed`, `do sed`). This is sed running as its own command (e.g.
# "grep x f; sed -i s/a/b/ f") rather than as a stdout-transforming pipe stage, so
# it can modify files and must be blocked.
_SED_AS_COMMAND_HEAD = re.compile(
    rf"(?:^|{_SEPARATOR_BEFORE_NEW_COMMAND})\s*{RESERVED_WORD_PREFIX}sed\b",
    re.IGNORECASE,
)

# Detects sed invoked with an in-place / script / quiet flag (-i, -e, -n). These
# flags appear on sed that is editing or executing programs, never on a harmless
# mention, so any occurrence is treated as execution regardless of position.
_SED_WITH_EXECUTION_FLAG = re.compile(
    r"\bsed\s+-[a-z]*[ien]",
    re.IGNORECASE,
)

# Detects a sed flag cluster that only reads (-n / -e without -i). Such a command
# writes to stdout and cannot touch a file, yet it is denied on purpose; the deny
# message for this shape says so and hands over the working replacements.
_SED_STDOUT_ONLY_FLAG = re.compile(
    r"\bsed\s+-[a-hj-z]*[en](?![a-hj-z]*i)",
    re.IGNORECASE,
)

# Captures the `N,Mp` line range of a `sed -n 'N,Mp' file` so the deny message
# can offer the equivalent awk invocation with the SAME numbers filled in.
_SED_LINE_RANGE = re.compile(r"(\d+),(\d+)p")

# Appended to the deny message when the matched sed only reads. This is the
# note that stops an agent treating the deny as a false positive and retrying
# with a different spelling of the same read.
_STDOUT_ONLY_DENY_NOTE = (
    "This deny is DELIBERATE, not a false positive: `sed -n` / `sed -e` "
    "without `-i` only prints to stdout and cannot modify a file, but `-n` "
    "and `-i` differ by one character, so the handler does not distinguish "
    "them. Use instead: the `Read` tool with `offset`/`limit` (prints the same "
    "line range), or `awk 'NR>={start} && NR<={end}' <file>` (no write path)."
)

# Detects sed run via xargs (e.g. "grep -rl X | xargs sed -i ..."). This is mass
# file modification and must be blocked even though a grep precedes it.
_SED_VIA_XARGS = re.compile(
    r"\|\s*xargs\s+.*\bsed\b",
    re.IGNORECASE,
)

# The git subcommands that take a message (`commit`, `merge -m`, `tag -m`),
# after any run of git global options (`-C <dir>`, `-c k=v`, `--git-dir=...`),
# by the shared invocation pattern.
_GIT_MESSAGE_SUBCOMMANDS: tuple[str, ...] = ("commit", "merge", "tag")
_GIT_MESSAGE_COMMAND = re.compile(
    GIT_INVOCATION + r"(?:" + "|".join(_GIT_MESSAGE_SUBCOMMANDS) + r")\b"
)


class SedBlockerHandler(PreToolUseHandlerBase):
    """Block sed used for file modification - Claude gets sed wrong and causes file destruction.

    PURPOSE: Prevent the LLM from running dangerous sed updates that cause
    widespread file damage. The rule is deny-by-default on the WORD `sed`
    in a Bash command, with five narrow exemptions -- it is not a list of
    write-capable shapes, and a sed that merely reads is still denied unless
    an exemption covers it (`-n` and `-i` differ by one character).

    Blocks:
    1. Any executed sed: at a command head, with an -i/-e/-n flag cluster
       (a stdout-only `-n`/`-e` deny is deliberate and its message says so),
       or via xargs
    2. Any other command carrying the word sed that no exemption covers
    3. Write tool creating .sh/.bash files containing sed commands

    Exempts (Bash):
    1. A `git commit`, `git merge` or `git tag` message mentioning sed, with no
       separator before it
    2. A `gh` issue/PR/release body mentioning sed, same separator rule
    3. A command containing a grep, or an echo without a `sed 's/` substitution
       (so `cat f | sed 's/x/y/' | grep z` passes, `... | wc -l` does not)
    4. A heredoc/redirect whose ONLY write target is a `.md` file, and whose
       sed text is never EXECUTED (`cat > NOTES.md <<'EOF'` mentioning sed is
       allowed; a command that actually RUNS sed, or that also writes a
       non-`.md` target, stays denied regardless of this exemption)
    5. Text that nothing in the command runs: a quoted heredoc whose receivers
       only read text, or literal text posted through a message verb
    Exempts (Write): markdown files (.md) -- documentation can mention sed

    Why sed is dangerous for LLMs:
    - Syntax errors destroy hundreds of files with find -exec
    - In-place editing (-i) is irreversible
    - Regular expressions are error-prone
    """

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.SED_BLOCKER,
            priority=Priority.SED_BLOCKER,
            tags=[HandlerTag.SAFETY, HandlerTag.BASH, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )
        # Word boundary pattern: \bsed\b matches "sed" as whole word
        self._sed_pattern = re.compile(r"\bsed\b", re.IGNORECASE)
        # Single deny concept (Plan 00116, Decision B): every matched shape --
        # Bash execution or a Write-tool shell script -- is the same violation.
        self._rule = Rule(
            rule_id=RuleID.SED_FILE_MODIFICATION,
            blocked="`sed`",
            why="Claude gets sed syntax wrong regularly and a single error can destroy "
            "hundreds of files",
            fix="Use the Edit tool (or parallel Haiku agents with Edit for bulk changes)",
            verbose=_SED_VERBOSE_CONTENT,
        )
        self._formatter = RuleFormatter()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Check if sed appears anywhere in bash commands or shell scripts."""
        tool_name = hook_input.get(HookInputField.TOOL_NAME)

        # Case 1: Bash tool - block sed EXCEPT in safe contexts
        if tool_name == ToolName.BASH:
            # A Code Mode `cd '<dir>' &&` prefix names a directory: its words are data.
            raw_command = get_bash_command(hook_input)
            command = blank_leading_cd_operand(raw_command) if raw_command else raw_command
            if command and self._sed_pattern.search(command):
                # ALLOW: text no command in the line can run (a message, a quoted heredoc)
                if self._only_names_it_in_text(command):
                    return False

                # ALLOW: git commands (commits, add, etc.)
                if self._is_git_command(command):
                    return False

                # ALLOW: GitHub CLI (gh) commands with sed in text content
                if self._is_gh_command(command):
                    return False

                # ALLOW: a heredoc/redirect writing ONLY to a .md target, whose
                # sed text is never executed (a mention in documentation, not a run)
                if self._is_markdown_only_write(command):
                    return False

                # ALLOW: safe read-only commands (grep, echo, cat, etc.)
                # BLOCK: Actual sed execution
                return not self._is_safe_readonly_command(command)

        # Case 2: Write tool - block shell scripts containing sed, allow markdown
        # Only applies in strict mode; direct_invocation_only skips this check
        blocking_mode = getattr(self, "_blocking_mode", SedBlockingMode.STRICT)
        if blocking_mode != SedBlockingMode.DIRECT_INVOCATION_ONLY:
            if tool_name == ToolName.WRITE:
                file_path = get_file_path(hook_input)
                if not file_path:
                    return False

                # ALLOW: Markdown files (documentation for humans)
                if file_path.endswith(".md"):
                    return False

                # BLOCK: Shell scripts with sed
                if file_path.endswith(".sh") or file_path.endswith(".bash"):
                    content = get_file_content(hook_input)
                    if content and self._sed_pattern.search(content):
                        return True

        return False

    def _only_names_it_in_text(self, command: str) -> bool:
        """Is every mention inside text that nothing in the command runs, now or later?

        True for literal text posted through a message verb, and for a quoted
        heredoc whose every receiver reads it as text. A shell, an unknown
        program, or a file the body is written to (a script may be run later)
        keeps the text judged.
        """
        if only_posts_literal_text(command):
            return True
        return self._sed_pattern.search(strip_never_run_heredoc_bodies(command)) is None

    def _is_git_command(self, command: str) -> bool:
        """Check if command is a git operation with sed in its arguments.

        Git commands are allowed to mention sed in commit messages, heredocs, etc.

        SAFE:
        - git commit -m "Fix sed blocker"
        - git commit -m "$(cat <<'EOF'\nBlock sed\nEOF\n)"
        - git add . && git commit -m "sed blocker"

        NOT SAFE (sed is separate command):
        - git diff && sed -i 's/foo/bar/g' file.txt
        - sed -i 's/foo/bar/g' file.txt && git commit

        Key: sed must appear AFTER 'git commit' (or `merge`/`tag`) in the command string.
        """
        # Text a data-sink heredoc carries is prose, so it is blanked first; what
        # remains is split where bash splits it (quote-aware, newline included),
        # and EVERY sed must sit in the same command as a `git commit` before it.
        if self._sed_pattern.search(command) is None:
            return False
        text = strip_quoted_heredoc_bodies(command)
        if _GIT_MESSAGE_COMMAND.search(text) is None:
            return False
        segments = split_unquoted_spans(text, SEGMENT_SEPARATORS)
        # A sed inside `$( )`, backticks or `<( )` is RUN by bash while the
        # message is built, so it is no mention. A span that cannot be placed
        # relaxes nothing.
        try:
            executed_spans = substitution_inner_spans(text)
        except UnplaceableSubstitutionError:
            return False
        # The span is a command of its own, so a quoted heredoc fed to a data
        # sink inside it (the `-m "$(cat <<'EOF' ... EOF)"` idiom) is blanked
        # there, where it is top level; a body bash RUNS is kept and found.
        for start, end in executed_spans:
            if self._sed_pattern.search(strip_quoted_heredoc_bodies(text[start:end])):
                return False
        for sed_match in self._sed_pattern.finditer(text):
            sed_pos = sed_match.start()
            segment_start = next(start for start, end in segments if start <= sed_pos <= end)
            message_command = _GIT_MESSAGE_COMMAND.search(text, segment_start, sed_pos)
            if message_command is None:
                # sed is a SEPARATE command (`git commit -m x && sed -i ...`, or
                # the same after a newline), not part of the commit message.
                return False
        return True

    def _is_gh_command(self, command: str) -> bool:
        """Check if command is a GitHub CLI (gh) operation with sed in text content.

        GitHub CLI commands are allowed to mention sed in their text arguments (issue bodies,
        PR descriptions, comments, etc.) because they're just creating documentation/text
        content, not executing sed.

        SAFE:
        - gh issue create --title "Block sed" --body "sed is dangerous"
        - gh pr create --title "Fix" --body "Blocks sed usage"
        - gh issue comment 123 --body "Do not use sed"
        - gh pr comment 456 --body "$(cat <<'EOF'\nPackage.resolved\nEOF\n)"

        NOT SAFE (sed is separate command):
        - gh issue list && sed -i 's/foo/bar/g' file.txt
        - sed -i 's/foo/bar/g' file.txt && gh pr create

        Key: sed must appear AFTER 'gh' command in the command string, not as a separate
        command chained with && or || or ;
        """
        # Check if this is a gh command (issue, pr, release, etc.)
        if re.search(r"\bgh\s+(issue|pr|release|gist|repo)\b", command):
            # Find position of 'gh' command
            gh_match = re.search(r"\bgh\s+(issue|pr|release|gist|repo)\b", command)
            if gh_match:
                gh_pos = gh_match.start()
                # Find position of 'sed'
                sed_match = self._sed_pattern.search(command)
                if sed_match:
                    sed_pos = sed_match.start()
                    # sed must come AFTER gh command to be part of the text content
                    if sed_pos > gh_pos:
                        # Check that sed is not a separate command (not after &&, ||, ;)
                        # Extract text between gh command and sed
                        text_between = command[gh_pos:sed_pos]
                        # If there's a command separator, sed is separate (NOT safe)
                        if re.search(r"[;&|]{1,2}\s*$", text_between):
                            return False
                        # sed is part of gh command arguments (SAFE)
                        return True

        return False

    def _is_markdown_only_write(self, command: str) -> bool:
        """Is this command a heredoc/redirect that writes ONLY to a `.md` file,
        with the sed text it carries never EXECUTED?

        Reuses the shared redirect-target parser (`scan_bash_write_destinations`,
        the same tokeniser `project_containment` uses to find what a Bash
        command names as a destination) rather than a second, weaker regex
        over the raw command text. The RAW (unresolved) destinations are
        enough here -- unlike a location guard, this handler only needs the
        target's extension, not its absolute path, so no `cwd` is required.
        Only `authored` destinations count: a mere relocation (`cp`/`mv`)
        puts no new sed-mentioning content on disk, so it is not what this
        exemption is for.

        Checked in this order:
        - `_executes_sed` first, so a command that genuinely RUNS sed is never
          exempted merely because it also happens to redirect to a `.md` file
          (`> x.md; sed -i ...` chains a separate, executed sed and must stay
          denied; an unquoted heredoc whose body carries `$(sed -i ...)`
          likewise still executes it).
        - every AUTHORED destination must be named and end in `.md` -- a
          command with no nameable destination (e.g. piped to an interpreter
          instead of redirected) or a MIXED target (`tee a.md b.sh`) is not
          exempted.
        """
        if self._executes_sed(command):
            return False
        scan = scan_bash_write_destinations(command)
        if scan.unreadable is not None:
            # Text the tokeniser could not read may write anything, so the
            # command is not provably `.md`-only (Plan 00466 N120).
            return False
        destinations = [d for d in scan.destinations if d.authored]
        return bool(destinations) and all(d.destination.endswith(".md") for d in destinations)

    def _executes_sed(self, command: str) -> bool:
        """Return True if the command actually EXECUTES sed (vs merely mentioning it).

        sed is treated as executed — and therefore dangerous — when it appears:
        - as a command head (start of command, or after ;, &&, ||), regardless of any
          grep/echo elsewhere in the command (e.g. "grep x f; sed -i s/a/b/ f");
        - with an execution flag (-i / -e / -n) anywhere; or
        - via xargs (e.g. "grep -rl X | xargs sed -i ...").

        sed used purely as a stdout-transforming pipe stage (e.g. "cat f | sed 's/x/y/'")
        is NOT matched here — that shape is judged by the grep/echo exemption, and
        is denied when neither is present.
        """
        return bool(
            _SED_AS_COMMAND_HEAD.search(command)
            or _SED_WITH_EXECUTION_FLAG.search(command)
            or _SED_VIA_XARGS.search(command)
        )

    def _is_safe_readonly_command(self, command: str) -> bool:
        """Check if command is exempt because it looks like a read of sed, not a run.

        Exempt (returns True):
        - a command containing a grep (searching for the word 'sed', or a pipeline
          such as `cat f | sed 's/x/y/' | grep z`)
        - an echo mentioning 'sed' WITHOUT a `sed 's/` substitution

        NOT exempt (returns False):
        - any command that EXECUTES sed (sed as a command head, sed -i/-e/-n, or
          sed via xargs) — even when a grep or echo also appears in the command;
        - find -exec sed (executing sed);
        - a pipe stage with neither grep nor echo (`cat f | sed 's/x/y/' | wc -l`),
          even though it cannot write — the exemption is a proxy, not a write check

        The execution check runs FIRST so that destructive sed chained after a grep
        (e.g. "grep x f; sed -i s/a/b/ f") is blocked rather than allowed by the
        presence of grep.
        """
        # FAIL-FAST: if sed is actually being executed, the command is never safe,
        # regardless of any grep/echo that also appears in it.
        if self._executes_sed(command):
            return False

        # Allow grep that searches for the word 'sed' without executing it, which
        # also passes `cat file | sed 's/x/y/' | grep z` (the _executes_sed guard
        # above already rejected -i / xargs / chained sed).
        if re.search(r"(^|\s|[;&|])\s*grep\s+", command):
            return True

        # For echo commands, only allow if NOT containing sed command patterns.
        if re.search(r"(^|\s|[;&|])\s*echo\s+", command):
            # Check for sed substitution patterns like 's/.../' inside the echoed text.
            has_sed_substitution = bool(re.search(r"\bsed\s+'s/", command, re.IGNORECASE))
            has_sed_substitution_double = bool(re.search(r'\bsed\s+"s/', command, re.IGNORECASE))

            # If echo contains actual sed command patterns, it's NOT safe.
            if has_sed_substitution or has_sed_substitution_double:
                return False

            # Echo just mentioning the word "sed" is safe.
            return True

        return False

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's blocking behaviour."""
        return [self._rule]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Block the operation with a verbose-first/terse-after explanation.

        Verbosity is decided per (transcript_path, rule_id) via the shared
        DisclosureTracker (Plan 00116, Decision G): the first fire for a given
        agent is verbose (full teaching content); subsequent fires for the
        SAME agent are terse. An event with no transcript_path fails toward
        verbose every time (unknown disclosure state -> more info) since
        there is no key to track against.
        """
        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure

        if transcript_path and tracker.was_disclosed(transcript_path, RuleID.SED_FILE_MODIFICATION):
            message = self._formatter.terse(self._rule)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.SED_FILE_MODIFICATION)
            message = self._formatter.verbose(self._rule)

        # A stdout-only sed is denied on purpose; the note is what stops the
        # agent reading the deny as a false positive, so it survives the
        # terse ladder step too.
        note = self._stdout_only_note(hook_input)
        if note:
            message = f"{message}\n\n{note}"

        return GatingResult(
            decision=Decision.DENY,
            reason=message,
        )

    @staticmethod
    def _stdout_only_note(hook_input: dict[str, Any]) -> str | None:
        """Return the deliberate-deny note when the Bash sed only reads.

        Applies to a `-n` / `-e` flag cluster with no `-i`. A `sed -n 'N,Mp'`
        line range is carried into the awk replacement so the agent can run
        it as-is; any other shape gets the placeholders.
        """
        if hook_input.get(HookInputField.TOOL_NAME) != ToolName.BASH:
            return None
        command = get_bash_command(hook_input)
        if not command or not _SED_STDOUT_ONLY_FLAG.search(command):
            return None
        line_range = _SED_LINE_RANGE.search(command)
        if line_range:
            return _STDOUT_ONLY_DENY_NOTE.format(start=line_range.group(1), end=line_range.group(2))
        return _STDOUT_ONLY_DENY_NOTE.format(start="a", end="b")

    def get_claude_md(self) -> str | None:
        return (
            "## sed_blocker — sed is forbidden for file modification\n\n"
            "`sed` is blocked because Claude gets sed syntax wrong and a single error "
            "can silently destroy hundreds of files with no recovery possible.\n\n"
            "**THE RULE IS DENY-BY-DEFAULT, NOT A LIST OF BAD PATTERNS.** Any Bash "
            "command containing the WORD `sed` is blocked unless it matches one of the "
            "six narrow exemptions below. This framing matters: an earlier version of "
            "this guidance listed specific blocked shapes, which read as though anything "
            "unlisted was fine. It is not — `python3 -c \"print('sed')\"` is blocked, and "
            "so is `xargs sed 's/a/b/'` despite having no `-i`, no command-head position "
            "and no pipe stage.\n\n"
            "**The six exemptions**:\n\n"
            "1. **None of 2 to 5 apply if sed is EXECUTED.** sed at a command HEAD (start, "
            "or after `;`, `&&`, `||`), any flag cluster containing `i`, `e` or `n`, or "
            "sed via `xargs`, is blocked no matter what else is in the command. So "
            "`grep x f; sed -i 's/a/b/' f` is still denied — the `grep` does not rescue "
            "it. Note `sed -n '1,20p' file` prints to stdout and cannot write, and is "
            "blocked anyway — DELIBERATELY, and the deny message says so: `-n` and "
            "`-i` differ by one character. `Read` with `offset`/`limit` does the same "
            "job, as does `awk 'NR>=1 && NR<=20' file`.\n"
            "2. A `git commit`, `git merge -m` or `git tag -m` message mentioning sed (sed "
            "must follow the git command with no command separator between; git's own "
            "global options such as `git -C <dir> commit` are fine).\n"
            "3. A `gh` issue/PR/release body mentioning sed (same separator rule).\n"
            "4. The command contains a `grep`, or an `echo` that does not itself carry a "
            "`sed 's/…'` substitution.\n"
            "5. A heredoc/redirect whose ONLY write target is a `.md` file, and whose sed "
            "text is never EXECUTED (`cat > NOTES.md <<'EOF'` mentioning sed in the body "
            "is allowed). Checked with the same `get_written_file_paths` accessor "
            "`lint_on_edit` uses to find what a Bash command AUTHORS, not a second regex "
            "over the raw text — so a command that also writes a non-`.md` target "
            "(`tee a.md b.sh`) or genuinely RUNS sed (`$(sed -i …)` in an UNQUOTED "
            "heredoc body, or a separate `; sed -i …` after the redirect) is NOT "
            "exempted and stays denied, whatever exemption 1 already covers.\n"
            "6. Text nothing in the command can run: a quoted heredoc whose every "
            "receiver only reads text (`cat`, `wc`, a teamchat message verb), or literal "
            "`printf`/`echo` text piped into a teamchat message verb. So a report ABOUT "
            "sed can be sent. A shell, an unknown program or a written script keeps the "
            "text judged.\n\n"
            "**Consequence worth internalising**: exemption 4 is a proxy for 'this looks "
            "read-only', and it is the reason two commands that BOTH cannot modify a file "
            "get opposite verdicts — `cat f | sed 's/x/y/' | grep z` is allowed while "
            "`cat f | sed 's/x/y/' | wc -l` is DENIED. Nothing about writing distinguishes "
            "them; only the presence of `grep`.\n\n"
            "**Write/Edit tool (a separate branch, different rule)**: a `.sh`/`.bash` file "
            "whose content contains sed is blocked; a `.md` file is always allowed; any "
            "other path is not examined.\n\n"
            "**The `.md` exemptions are NARROWER on the Bash branch.** `Write` allows "
            "ANY `.md` path unconditionally. The Bash branch (exemption 5) only allows a "
            "heredoc/redirect whose SOLE write target is `.md` and whose sed is never "
            "executed — `cat > NOTES.md <<'EOF'` mentioning sed is allowed, but "
            "`cat > x.md <<EOF` with `$(sed -i …)` in an UNQUOTED body, `cat <<'EOF' | "
            "bash` piping the body to an interpreter instead of writing it, a mixed "
            "target (`tee a.md b.sh`), and `> x.md; sed -i …` chaining a separate "
            "executed sed are all still denied. Also still allowed the older way: "
            "`echo 'avoid sed' > NOTES.md` (exemption 4, the echo has no substitution). "
            "**Write markdown about sed with the `Write` tool** when the shape is more "
            "than a plain heredoc/redirect, and none of this applies.\n\n"
            "**Use instead**:\n"
            "- `Edit` tool — safe, atomic, verifiable\n"
            "- Parallel Haiku agents with `Edit` tool for bulk changes across many files:\n"
            "  1. Identify all files to update\n"
            "  2. Dispatch one Haiku agent per file\n"
            "  3. Each agent uses the `Edit` tool (never `sed`)"
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for sed blocker handler."""
        from claude_code_hooks_daemon.core import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
            ToolPayload,
        )

        # Stated once; the prose is rendered from it (Plan 00243). Built with
        # `acceptance_path` rather than an open-coded string: `untracked/`
        # alone is not the sanctioned probe location, and this payload is now
        # DISPATCHED rather than read, so a regressed handler would leave the
        # file behind outside the acceptance directory.
        #
        # The `.sh` extension is load-bearing -- this handler only inspects
        # content for `.sh`/`.bash` writes -- so it must survive any later
        # move of this fixture.
        strict_mode_probe = ToolPayload(
            tool_name=ToolName.WRITE,
            tool_input={
                "file_path": acceptance_path(_FIXTURE_DIR, "test_sed_acceptance.sh"),
                "content": '#!/bin/bash\nsed -i "s/foo/bar/g" file.txt',
            },
        )

        return [
            AcceptanceTest(
                title="sed -i with substitution",
                command='sed -i "s/foo/bar/g" untracked/acceptance/sed_test.txt',
                dispatch_as_bash=True,
                description="Blocks sed -i (in-place editing) to prevent file destruction",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    rf"BLOCKED \[{RuleID.SED_FILE_MODIFICATION}\]",
                    r"Edit tool",
                ],
                setup_commands=['echo "test content" > untracked/acceptance/sed_test.txt'],
                cleanup_commands=["rm -f untracked/acceptance/sed_test.txt"],
                safety_notes="Uses a test file inside the gitignored acceptance directory - safe to test",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="sed -e command",
                command='sed -e "s/old/new/" untracked/acceptance/sed_test.txt',
                dispatch_as_bash=True,
                description="Blocks sed -e commands",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    rf"BLOCKED \[{RuleID.SED_FILE_MODIFICATION}\]",
                    r"Edit tool",
                ],
                safety_notes="Uses a test file inside the gitignored acceptance directory - safe to test",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="Write tool: shell script with sed (strict mode)",
                command=strict_mode_probe.as_instruction(),
                tool_payload=strict_mode_probe,
                description=(
                    "In strict mode (default), blocks the Write tool from creating shell "
                    "scripts containing sed. The hook should block the Write call before "
                    "the file is created. "
                    "NOTE: In direct_invocation_only mode this would be allowed."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    rf"BLOCKED \[{RuleID.SED_FILE_MODIFICATION}\]",
                    r"Edit tool",
                ],
                safety_notes=(
                    "Test uses Write tool to attempt creating a script - the hook blocks it "
                    "before the file is written. Only applies in default strict mode."
                ),
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
