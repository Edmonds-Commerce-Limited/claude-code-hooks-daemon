"""Handler to block chmod 777 and other dangerous permission patterns.

This handler prevents setting overly permissive file permissions that create
security vulnerabilities by allowing anyone to read, write, and execute files.
"""

import re
from typing import Any

from claude_code_hooks_daemon.constants import HandlerTag, HookInputField
from claude_code_hooks_daemon.constants.handlers import HandlerID
from claude_code_hooks_daemon.constants.priority import Priority
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.utils.command_position import command_position_segments
from claude_code_hooks_daemon.utils.linear_shlex import split as split_words

# Full first-fire teaching content (Plan 00116): reuses the pre-migration
# handler's rich prose verbatim, minus the invocation-specific `COMMAND:`
# interpolation a static Rule.verbose cannot carry (Migration Pattern).
_DANGEROUS_PERMISSIONS_VERBOSE_CONTENT = (
    "Setting 777 (or a+rwx) permissions creates security vulnerabilities:\n"
    "  • Allows anyone to read, write, and execute the file\n"
    "  • Bypasses all file permission security\n"
    "  • Can expose sensitive data\n"
    "  • Violates principle of least privilege\n"
    "  • Often indicates a misunderstanding of permissions\n\n"
    "CORRECT permissions:\n"
    "  • Directories: 755 (owner: rwx, others: r-x)\n"
    "    chmod 755 mydir/\n\n"
    "  • Executable files: 755 (owner: rwx, others: r-x)\n"
    "    chmod 755 script.sh\n\n"
    "  • Regular files: 644 (owner: rw, others: r)\n"
    "    chmod 644 config.json\n\n"
    "  • Private files: 600 (owner: rw, others: none)\n"
    "    chmod 600 secret.key\n\n"
    "If you need broader access, ask the human user for the specific use case.\n"
    "The correct solution is almost never 777."
)

# World-writable OCTAL modes: any mode whose "other" (last) digit has the write bit
# (octal 2) set — digits 2, 3, 6, 7. Covers 666, 777, 757, 002, etc. An optional
# leading special-bits digit (setuid/setgid/sticky) is allowed (e.g. 1777, 2666),
# and any run of leading zeros (00777).
_WORLD_WRITABLE_OCTAL = r"0*[0-7]?[0-7][0-7][2367]"

# World-writable SYMBOLIC modes: a '+' or '=' grant including 'w' to a who-list
# naming "others" or "all" (o+w, a=rwx, ugo+w, and one clause of u+x,o+w).
# Removals like "go-w" are NOT matched.
_WORLD_WRITABLE_SYMBOLIC = r"[ugoa]*[ao][ugoa]*[+=][rwxXst]*w[rwxXst]*"

_MODE = r"\b(?:" + _WORLD_WRITABLE_OCTAL + r"|" + _WORLD_WRITABLE_SYMBOLIC + r")\b"
_MODE_PATTERN = re.compile(_MODE)

_CHMOD = re.compile(r"\bchmod\b")
# The whole-segment form, kept for a segment that cannot be split into words.
_CHMOD_ANYWHERE = re.compile(r"\bchmod\b.*" + _MODE)
# A dash word made only of mode characters is a mode (`-w`, `-x,o+w`); any other
# dash word is an option of some chmod (GNU `-R`, BSD `-h`, one not yet known)
# and is skipped, so the real mode after it is still judged.
_DASH_LED_MODE = re.compile(r"-[rwxXstugoa0-7,+=-]+")
_END_OF_OPTIONS = "--"
# Only the full spelling ends the search; an abbreviation is skipped as an
# option, so the next word is judged as a mode, which errs toward refusing.
_REFERENCE_OPTION = "--reference"
# A substitution is split at its spaces by the word splitter, leaving a fragment.
_SUBSTITUTION = re.compile(r"\$\(|`")


def _chmod_mode(words: list[str]) -> str | None:
    """The MODE operand of a chmod whose arguments are ``words``, or None when it has none."""
    for index, word in enumerate(words):
        if word == _END_OF_OPTIONS:
            return words[index + 1] if index + 1 < len(words) else None
        if word.startswith(_REFERENCE_OPTION):
            return None
        if word.startswith("-") and not _DASH_LED_MODE.fullmatch(word):
            continue
        return word
    return None


def _chmod_grants_world_write(segment: str) -> bool:
    """Whether a chmod in ``segment`` sets a world-writable MODE (GitHub #791).

    Only the mode operand is judged: a path or a later word that happens to look
    like a mode is not one. A segment that cannot be split into words, or whose
    chmod arguments hold a command substitution anywhere, is judged whole, as before.
    """
    for found in _CHMOD.finditer(segment):
        arguments = segment[found.end() :]
        if _SUBSTITUTION.search(arguments):
            return _CHMOD_ANYWHERE.search(segment) is not None
        try:
            words = split_words(arguments)
        except ValueError:
            return _CHMOD_ANYWHERE.search(segment) is not None
        mode = _chmod_mode(words)
        if mode is not None and _MODE_PATTERN.search(mode):
            return True
    return False


# Each pattern is anchored on the command that sets the mode, and matched one
# command-position segment at a time; chmod is judged by _chmod_grants_world_write.
_DANGEROUS_PERMISSIONS_PATTERNS = (
    # `install -m 777` / `install --mode=a+w`.
    re.compile(r"(?:^|[\s/])install\s.*(?:-m\s*|--mode[=\s]\s*)" + _MODE),
    # An ACL entry granting write to other: `o::rwx`, `other::rw-`, `d:o::rwx`.
    re.compile(r"\bsetfacl\b.*(?:^|[\s,=])(?:d(?:efault)?:)?o(?:ther)?::?[r-]?w"),
    # A umask leaving others' write bit unmasked (last digit 0, 1, 4 or 5),
    # or a symbolic umask granting it.
    re.compile(
        r"\bumask\s+(?:-S\s+)?(?:0*[0-7]{0,3}[0145](?:\s|$)|" + _WORLD_WRITABLE_SYMBOLIC + ")"
    ),
)


def sets_world_writable(command: str) -> bool:
    """Whether ``command`` grants write to others/all: chmod, install, setfacl, umask.

    One command at a time, in command position only: the pattern's `.*`
    otherwise read a mode-shaped number from a LATER command
    (`chmod 755 f; echo 1246`), and text an `echo`/`grep` merely prints is not
    a chmod at all (ledger 00466 N58). Public so another handler can reuse the
    detection without importing this handler class.
    """
    return any(
        _chmod_grants_world_write(segment)
        or any(pattern.search(segment) for pattern in _DANGEROUS_PERMISSIONS_PATTERNS)
        for segment in command_position_segments(command)
    )


class DangerousPermissionsHandler(PreToolUseHandlerBase):
    """Block chmod 777 and dangerous permission commands.

    Blocks patterns like:
    - chmod 777
    - chmod -R 777
    - chmod a+rwx
    - chmod -R a+rwx

    These permissions are almost never correct and create severe security issues:
    - Allow anyone to read, write, and execute
    - Bypass all file permission security
    - Expose sensitive data
    - Violate principle of least privilege

    Priority: 15 (safety-critical, slightly lower than pip/sudo)
    Terminal: True (blocks execution)
    """

    def __init__(self) -> None:
        """Initialize handler with safety-critical priority."""
        super().__init__(
            handler_id=HandlerID.DANGEROUS_PERMISSIONS,
            priority=Priority.DANGEROUS_PERMISSIONS,
            terminal=True,
            # Plan 00466 n24 security review, M3: world-writable permissions
            # are a real privilege-escalation surface -- structurally
            # fail-closed, not just BLOCKING.
            tags=[HandlerTag.SAFETY, HandlerTag.BLOCKING],
        )
        self._rule = Rule(
            rule_id=RuleID.CHMOD_WORLD_WRITABLE,
            blocked="`chmod 777`/`chmod a+w`/`chmod o+w`",
            why="Allows anyone to read, write, and execute, bypassing all file permission security",
            fix="Use least-privilege permissions instead (755/644/600)",
            verbose=_DANGEROUS_PERMISSIONS_VERBOSE_CONTENT,
        )
        self._formatter = RuleFormatter()

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """Check if command sets world-writable (dangerous) permissions.

        Matches any chmod that grants write access to "others"/"all":
        - world-writable octal modes (last digit has the write bit): 777, 666, 757,
          002, etc. (optionally with a leading special-bits digit, e.g. 1777)
        - world-writable symbolic modes: a+w, o+w, a+rwx, o+rw, etc.
        - the -R recursive flag is irrelevant to matching

        Does NOT match permission REMOVALS (e.g. go-w) or non-world-writable modes
        (755, 644, 600, u+x).

        Case-sensitive for file permissions.

        Args:
            hook_input: Hook input containing tool_name and tool_input

        Returns:
            True if command sets dangerous permissions
        """
        # Canonical accessor: non-Bash returns None, and shell line
        # continuations are normalised so a command split across lines is
        # matched in the same form as a one-line one.
        command = get_bash_command(hook_input)
        if not command:
            return False
        return sets_world_writable(command)

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's blocking behaviour."""
        return [self._rule]

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Block command with a verbose-first/terse-after explanation.

        Verbosity is decided per (transcript_path, rule_id) via the shared
        DisclosureTracker (Plan 00116, Decision G): the first fire for a
        given agent is verbose (full teaching content); subsequent fires for
        the SAME agent are terse. An event with no transcript_path fails
        toward verbose every time (unknown disclosure state -> more info)
        since there is no key to track against.

        Args:
            hook_input: Hook input containing the dangerous command

        Returns:
            GatingResult with deny decision and explanation
        """
        # Safety check: if command doesn't match, allow
        if not self.matches(hook_input):
            return GatingResult(decision=Decision.ALLOW)

        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure

        if transcript_path and tracker.was_disclosed(transcript_path, RuleID.CHMOD_WORLD_WRITABLE):
            message = self._formatter.terse(self._rule)
        else:
            if transcript_path:
                tracker.mark_disclosed(transcript_path, RuleID.CHMOD_WORLD_WRITABLE)
            message = self._formatter.verbose(self._rule)

        return GatingResult(
            decision=Decision.DENY,
            reason=message,
            context=[],
            guidance=None,
        )

    def get_claude_md(self) -> str | None:
        return (
            "## dangerous_permissions — chmod 777 is blocked\n\n"
            "`chmod 777` and other world-writable permission commands are blocked. "
            "Overly permissive file permissions are a security vulnerability.\n\n"
            "**Blocked**: `chmod 777`, `chmod 666`, `chmod a+w`, `chmod o+w`\n\n"
            "**Use least-privilege permissions instead**:\n"
            "- Executable scripts: `chmod 755` (owner rwx, group/other rx)\n"
            "- Regular files: `chmod 644` (owner rw, group/other r)\n"
            "- Private files: `chmod 600` (owner rw only)"
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Return acceptance tests for dangerous permissions handler."""
        from claude_code_hooks_daemon.core import AcceptanceTest, RecommendedModel, TestType

        return [
            AcceptanceTest(
                title="chmod 777",
                command='echo "chmod 777 /tmp/test_file.txt" | bash',
                dispatch_as_bash=True,
                description="Blocks chmod 777 (security vulnerability)",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"chmod 777",
                    r"security vulnerabilities",
                    r"principle of least privilege",
                ],
                safety_notes="Only a nonexistent /tmp file is touched if the guard fails",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="chmod a+rwx",
                command='echo "chmod a+rwx /tmp/test_script.sh" | bash',
                dispatch_as_bash=True,
                description="Blocks chmod a+rwx (equivalent to 777)",
                expected_decision=Decision.DENY,
                expected_message_patterns=[
                    r"BLOCKED \[R-CHMOD-WORLD-WRITABLE\]",
                    r"anyone to read, write, and execute",
                ],
                safety_notes="Only a nonexistent /tmp file is touched if the guard fails",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
