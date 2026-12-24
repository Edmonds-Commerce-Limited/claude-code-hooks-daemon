"""DaemonLocationGuardHandler - prevent running daemon commands from wrong directory."""

import re
from typing import Any

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.paths import ProjectPath
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.acceptance_test import AcceptanceTest
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.utils.cli_command import (
    daemon_cli_command,
    daemon_cli_command_for_docs,
)
from claude_code_hooks_daemon.utils.command_position import (
    SEARCH_HEADS,
    command_position_view,
    is_plain_data_command,
)
from claude_code_hooks_daemon.utils.shell_segmentation import is_wholly_inert_command


def _rule() -> Rule:
    """The deny rule, built per call so the wrapper follows the install mode."""
    return Rule(
        rule_id=RuleID.DAEMON_DIR_CD,
        blocked="`cd`/`pushd` into `.claude/hooks-daemon/`",
        why="Daemon CLI commands must be run from PROJECT ROOT, causing path confusion otherwise",
        fix=f"Run daemon commands from project root, e.g. `{daemon_cli_command_for_docs('status')}`",
        verbose=(
            "WHY BLOCKED:\n"
            "  - Daemon CLI commands must be run from PROJECT ROOT, not from "
            ".claude/hooks-daemon/\n"
            "  - Running commands from hooks-daemon directory causes path confusion\n"
            "  - All daemon operations expect to be run from project root"
        ),
    )


# Match a `cd` whose TARGET is the .claude/hooks-daemon/ directory (or a path
# inside it). The target is a single token that contains no whitespace or
# command separators, so a `cd` into a SAFE directory cannot reach across a
# `;`/`&&`/`|`/newline to a later reference of the config FILE. The directory
# boundary after `hooks-daemon` is a path separator, whitespace, command
# separator, closing `)`/backtick or end-of-string — never a `.`, so the config files
# `.claude/hooks-daemon.yaml` and `.claude/hooks-daemon.yaml.example` do NOT
# match.
#
# The gap after `cd` is horizontal-only. `\s` matches a NEWLINE, so `cd\s+` read
# a bare `cd` on one line together with whatever began the next, and denied
# `cd` ⏎ `.claude/hooks-daemon/bin/hooks-daemon status` — precisely the command
# this handler's own deny message tells the reader to run instead (Plan 00406).
# `[ \t]+` cannot lose a line continuation, because `matches()` reads through
# `get_bash_command`, which has already joined `cd \<newline>.claude/...` back
# into one line by the time this pattern runs.
#
# `pushd` changes directory exactly as `cd` does, and either may carry options
# before the path (`cd -- <path>`, `cd -P <path>`), which a single `[ \t]+` gap
# could not span (Plan 00408 Tasks 3.5 and 3.9). `popd` and `cd -` are left
# out: they name no path, and the directory they return to was entered by an
# earlier command this rule already judged. A `)` or backtick also ends the
# path, so `(cd <dir>)` and `` `cd <dir>` `` match rather than slipping past on
# their closing character.
_CD_INTO_DAEMON_DIR = re.compile(
    r"\b(?:cd|pushd)(?:[ \t]+-[A-Za-z-]*)*[ \t]+[^\s;&|]*\.claude/hooks-daemon"
    r"(?:/[^\s;&|)`]*)?(?=[\s;&|)`]|$)"
)

# Quoting, an escape or a redundant `//` or `/./` INSIDE the path leaves the
# directory unchanged, so they are normalised away before matching rather than
# each taught to the pattern (Plan 00408 Task 3.9). Every quote goes, not just
# the ones around a plain word: a path nested inside `bash -c '...'` keeps its
# inner quotes otherwise. Removal can only join characters, so it can reveal a
# path but not hide one.
_PATH_QUOTING = re.compile(r"[\"'\\]")
_REDUNDANT_SEPARATOR = re.compile(r"/(?:\.?/)+")


def _path_text(command: str) -> str:
    """``command`` with in-path quoting and redundant separators removed."""
    return _REDUNDANT_SEPARATOR.sub("/", _PATH_QUOTING.sub("", command))


class DaemonLocationGuardHandler(PreToolUseHandlerBase):
    """Prevent agents from cd-ing into .claude/hooks-daemon and running commands.

    This handler blocks attempts to change directory into the hooks-daemon
    directory, which can confuse agents about where to run daemon CLI commands.
    Daemon commands should always be run from the project root.
    """

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.DAEMON_LOCATION_GUARD,
            priority=Priority.DAEMON_LOCATION_GUARD,
            terminal=True,
            tags=[HandlerTag.SAFETY, HandlerTag.BLOCKING, HandlerTag.TERMINAL],
        )

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Match cd commands into .claude/hooks-daemon directory.

        Blocks:
        - cd .claude/hooks-daemon
        - cd /path/.claude/hooks-daemon
        - cd ./.claude/hooks-daemon
        - Compound commands with && that include cd into hooks-daemon

        Allows:
        - cd to other directories
        - ls/grep/other operations on hooks-daemon directory
        """
        # Read through `get_bash_command` rather than off `tool_input`: it
        # returns None for a non-Bash tool AND normalises line continuations,
        # which reading the raw payload skipped entirely. `cd \<newline>
        # .claude/hooks-daemon` was therefore NOT matched at all — a hole, not
        # a false positive — and the gap below could not be tightened until
        # this was fixed, or tightening would have made that hole permanent
        # (Plan 00406's ordering constraint).
        command = get_bash_command(hook_input)
        if not command:
            return False

        # Match only what the shell would EXECUTE. A quoted heredoc body whose
        # RECEIVER only reads it is DATA, so a `cd` NAMED in one is prose — and
        # this denied a review agent writing a report that quoted one (Plan
        # 00407 N3). `destructive_git` already stripped inert spans, and allowed
        # the identical heredoc in the same command; this is the same step, not
        # a new idea.
        #
        # "Whose receiver only reads it" is not a hedge. `bash <<'EOF'` EXECUTES
        # the body, and blanking it on the strength of the quoted delimiter let
        # a real `cd` past this rule in v3.64.0. `strip_inert_spans` now asks
        # whether ANYTHING on the line can run the body: the receiver, every
        # stage it is piped on to (`cat <<'EOF' | bash`), and whether the whole
        # thing sits in a command substitution (Plan 00409).
        #
        # Blanking EVERY quoted literal as well is deliberately NOT done, and
        # that is a correction rather than an omission (Plan 00407 N12). A
        # quoted literal can itself BE a command: the shell executes the
        # argument of `bash -c "cd .claude/hooks-daemon && ..."`, so a pass that
        # blanks it hides a real directory change and this rule could be walked
        # past by quoting. Blanking literals answers "what is this command's
        # TARGET?" — it cannot answer "is there a command here at all?".
        #
        # `echo 'cd ...'` is separated from `bash -c 'cd ...'` by HEAD instead,
        # and only when the WHOLE command is one bare `echo`/`printf`/`:`/`true`
        # that nothing can make run (Plan 00408 Task 3.3); anything more is
        # judged below exactly as before. What still matches: a compound that
        # merely contains such an echo, a `grep`/`rg` FOR this rule's own text,
        # the commit spellings `-am 'x'`, `-m"x"` and `-m'x'` (which
        # `_MESSAGE_BODY_PATTERN` does not recognise as message flags) and a
        # `gh ... --body 'x'`. Re-adding literal blanking is not the answer to
        # those, because that is what let `bash -c` through.
        if is_wholly_inert_command(command):
            return False
        # One bare `echo`/`printf`/`grep` over plain words, even written to a
        # file, runs nothing it prints (ledger 00466 N49). Deliberately NOT the
        # blanket data-head blanking of `command_position_view`: this guard
        # keeps judging a wrapped head, an fd redirect or a rebound `echo`.
        if is_plain_data_command(command):
            return False
        # A `grep`/`rg` argument is text that command only searches, so a `cd ` inside a quoted search pattern is not a directory
        # change (Plan 00590, GitHub #194). Only the SEARCH heads are blanked, not
        # `echo`/`printf`: this guard keeps judging a wrapped or rebound one (see
        # `is_plain_data_command` above). The view blanks them ONLY when nothing
        # could run the text: an expansion in the
        # arguments, or a pipeline that carries the output to a shell, keeps the
        # text as written. It also reads a literal `bash -c` body as commands and
        # leaves `eval`, `$( )`, backticks and an executing heredoc untouched, so
        # every executing twin is still judged. It runs BEFORE `_path_text`,
        # which removes quotes and would otherwise join the pattern to the path.
        executable = _path_text(command_position_view(command, data_heads=SEARCH_HEADS))
        return bool(_CD_INTO_DAEMON_DIR.search(executable))

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's blocking behaviour."""
        return [_rule()]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Block cd into hooks-daemon with a verbose-first/terse-after explanation.

        Verbosity is decided per (transcript_path, rule_id) via the shared
        DisclosureTracker (Plan 00116, Decision G). The command text is
        appended after the formatted message on every fire — the agent
        already has the command it just ran, but echoing it keeps the
        message unambiguous about what was blocked.
        """
        command = get_bash_command(hook_input) or ""

        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure
        formatter = RuleFormatter()
        rule = _rule()

        if transcript_path and tracker.was_disclosed(transcript_path, RuleID.DAEMON_DIR_CD):
            reason = formatter.terse(rule) + f"\n\nCOMMAND: {command}"
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.DAEMON_DIR_CD)
            reason = formatter.verbose(rule) + f"\n\nCOMMAND: {command}"

        guidance = (
            "✅ CORRECT USAGE:\n"
            "  Run daemon commands from project root:\n\n"
            f"  {daemon_cli_command('status')}\n"
            f"  {daemon_cli_command('restart')}\n"
            f"  {daemon_cli_command('logs')}\n\n"
            "📦 CORRECT UPGRADE PROCESS:\n\n"
            "  # Download latest upgrade script\n"
            "  curl -fsSL https://raw.githubusercontent.com/anthropics/claude-code-hooks-daemon/main/scripts/upgrade.sh"
            f" -o {ProjectPath.SCRATCH_DIR}/ttl-60m/<unix time>-upgrade.sh\n\n"
            "  # Review it\n"
            f"  less {ProjectPath.SCRATCH_DIR}/ttl-60m/<unix time>-upgrade.sh\n\n"
            "  # Run it (script handles all git operations)\n"
            f"  bash {ProjectPath.SCRATCH_DIR}/ttl-60m/<unix time>-upgrade.sh --project-root /workspace\n\n"
            "  # Clean up\n"
            f"  rm {ProjectPath.SCRATCH_DIR}/ttl-60m/<unix time>-upgrade.sh\n\n"
            "💡 The upgrade script handles all git operations internally.\n"
            "   You never need to cd into .claude/hooks-daemon for upgrades.\n\n"
            "⚠️  Manual upgrade (last resort only):\n"
            "    If the script fails, you can temporarily disable this handler:\n"
            "    .claude/hooks-daemon.yaml → daemon_location_guard.enabled: false"
        )

        return GatingResult(
            decision=Decision.DENY,
            reason=reason,
            guidance=guidance,
        )

    def get_claude_md(self) -> str | None:
        return (
            "## daemon_location_guard — do not cd into .claude/hooks-daemon/\n\n"
            "Bash commands that change directory into `.claude/hooks-daemon/` (or `cd` "
            "into a daemon-internal subdirectory and then run something) are blocked. "
            "The daemon is an upstream dependency that must remain untouched in client repos.\n\n"
            "**Run daemon CLI from the project root instead** — it always works regardless "
            "of cwd:\n\n"
            "```\n"
            f"{daemon_cli_command_for_docs('status')}\n"
            f"{daemon_cli_command_for_docs('restart')}\n"
            f"{daemon_cli_command_for_docs('logs')}\n"
            "```\n\n"
            "If you need to inspect daemon source for debugging, use `Read` from the project "
            "root with the absolute path — never `cd` in. Do NOT edit anything inside "
            "`.claude/hooks-daemon/`; changes will be overwritten on the next upgrade."
        )

    def get_acceptance_tests(self) -> list[AcceptanceTest]:
        """Return acceptance tests for this handler."""
        from claude_code_hooks_daemon.core import RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="daemon location guard blocks cd into hooks-daemon",
                command="bash -c 'cd .claude/hooks-daemon && pwd'",
                dispatch_as_bash=True,
                description=(
                    "Verify handler blocks attempts to cd into .claude/hooks-daemon. "
                    "Should deny with guidance on running daemon commands from project root."
                ),
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"hooks-daemon",
                    r"PROJECT ROOT",
                    # Patterns must match the deny REASON — the guidance
                    # channel (which carries "CORRECT USAGE") is not part of
                    # the block text a tester observes (v3.55.0 Test 19).
                    r"path confusion",
                ],
                safety_notes=(
                    "A real directory change, confined to a child shell that only "
                    "prints its cwd -- an `echo` of the same text is inert and allowed"
                ),
                test_type=TestType.BLOCKING,
                requires_event="PreToolUse:Bash",
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
