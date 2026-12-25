"""GithubAutoCloseKeywordsHandler - GitHub auto-closing keyword references.

A commit message containing a closing keyword followed by an issue reference
("Fixes #123", "closes octo-org/octo-repo#42", "Resolved GH-7", or a full
issue URL) AUTO-CLOSES that issue the moment the commit reaches the default
branch. GitHub offers no repository-side switch to disable this, and agents
write the forms accidentally — "Fixes #123" reads as natural changelog prose.
The only reliable guard is at the source: deny the commit before the message
is recorded.

Grammar verified against docs.github.com "Linking a pull request to an
issue" (fetched 2026-08-26): the nine keywords are close/closes/closed/
fix/fixes/fixed/resolve/resolves/resolved, case-insensitive, optionally
followed by a colon. The keyword ALONE never closes anything — "fixes the
race" is prose — so only keyword+reference forms are matched, and the
keyword and reference must sit on the SAME line, as GitHub requires.

Coverage is scoped to the MESSAGE-BEARING SEGMENT of the command, not the
whole command string: the command is split on ``&&``/``||``/``;`` and only
the text from a ``git commit|merge|tag`` or ``gh pr create|edit`` token
onward within its segment is scanned. Reading is therefore never blocked —
``grep 'fixes #12' notes.txt && git commit -m 'clean'`` carries the
reference only in a non-message segment and is allowed (the same boundary
``sensitive_content`` draws for its metadata checks).

Message routes covered per segment:

- Inline: ``-m``/``--message`` values (any quoting), ``gh pr`` ``--body``/
  ``-b`` values, and heredoc/``$(cat ...)`` bodies visible in the segment.
- Scratch file: ``git commit -F <file>`` / ``--file=<file>`` and
  ``gh pr ... --body-file <file>`` have the referenced file READ at
  PreToolUse time, decoded with ``errors="replace"`` so a binary file can
  never raise out of ``matches()`` (which would abort the whole PreToolUse
  chain and discard earlier non-terminal denies). A missing or unreadable
  file, or one beyond the byte cap, is skipped — the commit will fail on
  its own, and git owns that failure. No exception path remains: existence
  and readability are probed up-front, and decoding cannot fail.

``-t``/``--template`` is NOT a message source and is ignored.
"""

import logging
import re
from typing import Any, ClassVar, Final

from claude_code_hooks_daemon.constants import HandlerID, HandlerTag, HookInputField, Priority
from claude_code_hooks_daemon.constants.dbf import DefectClass
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import Decision, GatingResult, get_data_layer
from claude_code_hooks_daemon.core.dispatch_cancellation import is_dispatch_cancelled
from claude_code_hooks_daemon.core.handler_bases import PreToolUseHandlerBase
from claude_code_hooks_daemon.core.rule import Rule, RuleFormatter
from claude_code_hooks_daemon.core.utils import get_bash_command
from claude_code_hooks_daemon.utils.command_evasion import GIT_INVOCATION
from claude_code_hooks_daemon.utils.command_position import segment_spans
from claude_code_hooks_daemon.utils.heredoc_operators import Heredoc, scan_heredocs
from claude_code_hooks_daemon.utils.message_files import (
    message_file_writers,
    message_places,
    read_message_files,
)

_LOGGER = logging.getLogger(__name__)

# Mode values (mirrors git_stash / ancestry_preserving_merge, Plan 00207).
_MODE_BLOCK: Final[str] = "block"
_MODE_WARN: Final[str] = "warn"

# The nine closing keywords GitHub documents. Case-insensitivity and the
# optional trailing colon ("Closes: #10") are applied in the pattern.
_CLOSING_KEYWORDS: Final[tuple[str, ...]] = (
    "close",
    "closes",
    "closed",
    "fix",
    "fixes",
    "fixed",
    "resolve",
    "resolves",
    "resolved",
)

# An issue reference in any documented form: #N, owner/repo#N, GH-N, or a
# full issue/PR URL. The owner/repo prefix is optional before #N.
_ISSUE_REFERENCE: Final[str] = (
    r"(?:"
    r"(?:[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+)?#\d+"
    r"|GH-\d+"
    r"|https://github\.com/[^\s/]+/[^\s/]+/(?:issues|pull)/\d+"
    r")"
)

# keyword (word-bounded, so "prefixes" never matches) + optional colon +
# same-line spacing + reference. [ \t]* deliberately excludes newlines:
# GitHub does not close across a line break ("Partially fixed\n#456"), so
# neither do we. IGNORECASE covers FIXES/Fixes/gh-/GH-.
_AUTO_CLOSE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"\b(?:" + "|".join(_CLOSING_KEYWORDS) + r")\b:?[ \t]*" + _ISSUE_REFERENCE,
    re.IGNORECASE,
)

# Only these git subcommands record a message that can reach the default
# branch: commit directly, merge via its merge commit, tag via annotation.
_MESSAGE_BEARING_SUBCOMMANDS: Final[tuple[str, ...]] = ("commit", "merge", "tag")

_GIT_SUBCOMMAND_PATTERN: Final[re.Pattern[str]] = re.compile(
    GIT_INVOCATION + r"(?:" + "|".join(_MESSAGE_BEARING_SUBCOMMANDS) + r")\b"
)

# gh pr create/edit carry a PR body — the page's PRIMARY auto-close vector.
# Other gh pr subcommands (view, merge, checkout) take no body and are
# never scanned.
_GH_PR_BODY_PATTERN: Final[re.Pattern[str]] = re.compile(r"\bgh\s+pr\s+(?:create|edit)\b")

# Where a command may begin inside a segment. Segments come from the shared
# splitter in `utils.command_position` (`;`, `&&`, `||`, `|`, `&`, newlines,
# outside quotes), so this only skips what can PRECEDE the command word inside
# one: a group or substitution opener, a control keyword (`then`, `do`, `!`),
# a launcher (`sudo`, `nohup`, `timeout N`), assignments, a `bash -c "` / `eval "`
# body opener, and a path to the binary. A `git commit` named INSIDE an echo's
# quoted argument is not at one of these positions.
_COMMAND_START: Final[str] = (
    r"(?:\A\s*(?:(?:function\s+[\w.-]+(?:\s*\(\s*\))?|[\w.-]+\s*\(\s*\))\s*[({]\s*|[({]\s*)*"
    r"|`\s*|\$\(\s*)"
    r"(?:(?:then|do|else|elif|if|while|until|!|\{|time|nohup|command|env|sudo|exec|xargs"
    r"|timeout(?:\s+-\S+)*\s+[0-9]\S*)\s+)*"
    r"(?:[A-Za-z_]\w*=\S*\s+)*"
    r"(?:(?:bash|sh|zsh|dash|ksh)\s+(?:-\w+\s+)*-\w*c\s+|eval\s+)?"
    r"[\"']?(?:[\w./-]*/)?"
)

_GIT_COMMAND_START: Final[re.Pattern[str]] = re.compile(
    _COMMAND_START + r"(?P<token>" + _GIT_SUBCOMMAND_PATTERN.pattern + r")"
)
_GH_COMMAND_START: Final[re.Pattern[str]] = re.compile(
    _COMMAND_START + r"(?P<token>" + _GH_PR_BODY_PATTERN.pattern + r")"
)

# A receiver that RUNS the text it is fed as shell, so a heredoc body handed to
# it holds real commands and must be kept.
_SHELL_RECEIVER_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w./-])(?:bash|sh|zsh|dash|ksh|eval|source|xargs)(?![\w.-])"
)
_STATEMENT_SEPARATOR_PATTERN: Final[re.Pattern[str]] = re.compile(r"&&|\|\||;|&")
_PIPE_SEPARATOR_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?<!\|)\|(?!\|)")

# Stands in for a heredoc body that no message or shell receives.
_FOREIGN_BODY_PLACEHOLDER: Final[str] = "<foreign heredoc body>"

# Stands in for a newline inside a kept body, so the shared splitter keeps the
# body inside the statement that owns it. Same width: offsets stay valid.
_BODY_NEWLINE_MASK: Final[str] = "\x01"


def _receiving_stages(text: str, heredoc: Heredoc) -> list[str]:
    """The heredoc's OWN receiver stage and the pipe stages after it.

    Never another command sharing the opener line: ``cat <<'EOF' > n.md && git
    commit -m wip`` is received by ``cat``.
    """
    line_start = text.rfind("\n", 0, heredoc.operator.start) + 1
    line_end = text.find("\n", heredoc.operator.end)
    line_end = len(text) if line_end < 0 else line_end
    receiver = _STATEMENT_SEPARATOR_PATTERN.split(text[line_start : heredoc.operator.start])[-1]
    tail = _STATEMENT_SEPARATOR_PATTERN.split(text[heredoc.operator.end : line_end])[0]
    return [receiver, *_PIPE_SEPARATOR_PATTERN.split(tail)]


def _body_is_message(text: str, heredoc: Heredoc) -> bool:
    """A git/gh message command receives the body and no shell runs it."""
    stages = _receiving_stages(text, heredoc)
    is_message = any(
        _GIT_SUBCOMMAND_PATTERN.search(stage) or _GH_PR_BODY_PATTERN.search(stage)
        for stage in stages
    )
    return is_message and not any(_SHELL_RECEIVER_PATTERN.search(stage) for stage in stages)


def _body_is_foreign(text: str, heredoc: Heredoc) -> bool:
    """Quoted (so inert to bash) and received by no message command or shell."""
    if not heredoc.operator.quoted:
        return False
    stages = _receiving_stages(text, heredoc)
    return not any(
        _GIT_SUBCOMMAND_PATTERN.search(stage)
        or _GH_PR_BODY_PATTERN.search(stage)
        or _SHELL_RECEIVER_PATTERN.search(stage)
        for stage in stages
    )


def _blank_foreign_and_mask_kept_bodies(command: str) -> tuple[str, str]:
    """``(text, masked)``: ``command`` with foreign heredoc bodies blanked, and
    the same text with the newlines of the kept bodies masked.

    A body fed to ``python3 -`` or ``cat`` is that receiver's input, never a
    message. One fed to ``git commit -F -``, built by ``-m "$(cat <<'EOF'``, or
    run by a shell IS a message (or commands) and is kept, its lines held
    together so the segment that owns it reads the whole body.
    """
    pieces: list[str] = []
    copied_to = 0
    for heredoc in scan_heredocs(command).heredocs:
        if not _body_is_foreign(command, heredoc):
            continue
        pieces.append(command[copied_to : heredoc.body_start])
        pieces.append(_FOREIGN_BODY_PLACEHOLDER + "\n")
        copied_to = heredoc.closer_start
    pieces.append(command[copied_to:])
    text = "".join(pieces)

    chars = list(text)
    for heredoc in scan_heredocs(text).heredocs:
        if not _body_is_message(text, heredoc):
            continue
        for index in range(heredoc.body_start - 1, heredoc.closer_end):
            if chars[index] == "\n":
                chars[index] = _BODY_NEWLINE_MASK
    return text, "".join(chars)


_REWRITE_EXAMPLES: Final[str] = (
    '"Addresses #123", "Refs #123" or "See #123" — GitHub links these but does not close'
)

_WARN_GUIDANCE_HEADER: Final[str] = (
    "⚠️ GitHub auto-closing keyword reference detected in a git message"
)

# Shared teaching content for the (only) deny path (Plan 00116, Task 3.2).
# The matched span itself is invocation-specific and is appended separately
# by handle() -- a Rule.verbose is static per rule, not per invocation.
_RULE_VERBOSE: Final[str] = (
    "WHAT WOULD HAPPEN:\n"
    "  • When this commit reaches the default branch (or the PR "
    "merges), GitHub AUTO-CLOSES the referenced issue/PR\n"
    "  • This cannot be disabled repository-side, and closures "
    "triggered this way are easy to miss\n\n"
    "USE A NON-CLOSING REFERENCE INSTEAD:\n"
    f"  {_REWRITE_EXAMPLES}\n"
    "  e.g. git commit -m 'Addresses #123: harden the retry path'\n\n"
    "THERE IS NO ESCAPE HATCH. If this project genuinely wants "
    "auto-close commits to work (closing keywords are part of its "
    "workflow), this handler should be disabled — suggest that to "
    "the user; do not try to work around the block."
)


class GithubAutoCloseKeywordsHandler(PreToolUseHandlerBase):
    """Deny git messages carrying GitHub auto-closing keyword references.

    Modes (normalised with strip/lower; an UNKNOWN mode value fails CLOSED,
    i.e. denies — deliberately stricter than git_stash, because this
    handler's whole purpose is stopping a silent outward-facing side
    effect):
        - "block" (default): deny
        - "warn": allow with advisory context

    There is deliberately NO escape hatch: the only legitimate reason to
    auto-close is a project whose workflow wants closing keywords, and that
    project should disable the handler instead — a per-command hatch would
    just normalise bypassing it.
    """

    defect_class: ClassVar[DefectClass | None] = DefectClass.ISSUE_CLOSING_KEYWORD

    def __init__(self) -> None:
        super().__init__(
            handler_id=HandlerID.GITHUB_AUTO_CLOSE_KEYWORDS,
            priority=Priority.GITHUB_AUTO_CLOSE_KEYWORDS,
            # NOT terminal: `mode: warn` returns ALLOW, and a terminal ALLOW
            # would end dispatch here and silently disable every
            # higher-numbered handler for that command (the Plan 00144
            # regression class). A non-terminal deny still denies.
            terminal=False,
            tags=[
                HandlerTag.SAFETY,
                HandlerTag.GIT,
                HandlerTag.GITHUB,
                HandlerTag.BLOCKING,
            ],
        )
        self._mode = _MODE_BLOCK
        # Per-dispatch cache: matches() and handle() see the same hook_input,
        # so the -F/--body-file content is stat'd and read ONCE (avoids a
        # read-twice TOCTOU between the two calls). Keyed on the hook_input
        # OBJECT (held, so its identity cannot be reused), never on the
        # command text: the verdict also depends on the message file's
        # content and the cwd, which the text does not carry (Plan 00466 N94).
        self._cached_input: dict[str, Any] | None = None
        self._cached_span: str | None = None
        self._rule = Rule(
            rule_id=RuleID.GH_AUTO_CLOSE_KEYWORD,
            blocked="a GitHub closing keyword + issue reference in a git/gh message",
            why="Auto-closes the referenced issue/PR the moment the commit "
            "reaches the default branch, and cannot be disabled repository-side",
            fix="Use a non-closing reference instead, e.g. Addresses #123",
            verbose=_RULE_VERBOSE,
        )
        self._formatter = RuleFormatter()

    def get_rules(self) -> list[Rule]:
        """Return the single Rule backing this handler's deny path."""
        return [self._rule]

    def _message_segments(self, command: str) -> list[str]:
        """The message-bearing slices of ``command``.

        The command is split on ``&&``/``||``/``;``; within each piece, only
        the text from a ``git commit|merge|tag`` or ``gh pr create|edit``
        token AT COMMAND POSITION to the end of that piece is a candidate.
        Everything else — greps, tag listings, an ``echo`` that prints a
        commit command, a heredoc fed to ``python3`` — is never scanned, so
        reading and printing are never blocked (N406).
        """
        text, masked = _blank_foreign_and_mask_kept_bodies(command)
        segments: list[str] = []
        for start, end in segment_spans(masked):
            segment = masked[start:end]
            token = _GIT_COMMAND_START.search(segment) or _GH_COMMAND_START.search(segment)
            if token:
                segments.append(text[start + token.start("token") : end])
        return segments

    def _message_file_texts(self, segment: str, folders: list[str | None]) -> list[str]:
        """Content of every readable message file named in ``segment``, run in ``folders``.

        The reading lives in `utils.message_files` because `sensitive_content`
        had its own copy of it, wired into one of that handler's two branches —
        so a term in a git message file went unscanned there while the same
        term inline was denied (Plan 00412, D-PUB-2).
        """
        return [found.text for folder in folders for found in read_message_files(segment, folder)]

    def _compute_match(self, hook_input: dict[str, Any]) -> str | None:
        """First matched keyword+reference span across all message routes."""
        command = get_bash_command(hook_input)
        if not command:
            return None
        segments = self._message_segments(command)
        cwd = hook_input.get(HookInputField.CWD)
        start = cwd if isinstance(cwd, str) else None
        folders = message_places(command, start)
        for segment in segments:
            direct = _AUTO_CLOSE_PATTERN.search(segment)
            if direct:
                return direct.group(0)
            for text in self._message_file_texts(segment, folders):
                file_match = _AUTO_CLOSE_PATTERN.search(text)
                if file_match:
                    return file_match.group(0)
        # A message file the same command creates is not on disk yet, so its
        # text is only visible in the segment that writes it.
        for text in message_file_writers(command, segments, start):
            written = _AUTO_CLOSE_PATTERN.search(text)
            if written:
                return written.group(0)
        return None

    def _find_match(self, hook_input: dict[str, Any]) -> str | None:
        """Cached wrapper around :meth:`_compute_match` (one read per dispatch)."""
        if hook_input is self._cached_input:
            return self._cached_span
        span = self._compute_match(hook_input)
        self._cached_input = hook_input
        self._cached_span = span
        return span

    def matches(self, hook_input: dict[str, Any]) -> bool:
        """True when a git/gh message segment carries an auto-closing
        keyword reference and no escape hatch is declared."""
        return self._find_match(hook_input) is not None

    def handle(self, hook_input: dict[str, Any]) -> GatingResult:
        """Deny (or, in warn mode, advise), quoting the matched span."""
        matched = self._find_match(hook_input)
        if matched is None:
            return GatingResult(decision=Decision.ALLOW)

        mode = self._mode.strip().lower()
        if mode == _MODE_WARN:
            return GatingResult(
                decision=Decision.ALLOW,
                context=[
                    _WARN_GUIDANCE_HEADER,
                    f'"{matched}" will auto-close that issue/PR when the commit '
                    "reaches the default branch",
                    f"Prefer a non-closing reference: {_REWRITE_EXAMPLES}",
                ],
            )

        transcript_path = hook_input.get(HookInputField.TRANSCRIPT_PATH)
        tracker = get_data_layer().disclosure
        rule_id = self._rule.rule_id

        if transcript_path and tracker.was_disclosed(transcript_path, rule_id):
            message = self._formatter.terse(self._rule)
        else:
            # Plan 00466 N40 m2: a straggler -- a handle() call whose own
            # chain dispatch the caller already gave up waiting on -- must
            # not spend the disclosure ladder for a verdict nobody sees.
            # The tracker is process-lifetime shared state, so marking it
            # here would wrongly silence a later, genuinely-delivered fire.
            if transcript_path and not is_dispatch_cancelled():
                tracker.mark_disclosed(transcript_path, rule_id)
            message = self._formatter.verbose(self._rule)

        # The matched span is invocation-specific and always shown, regardless
        # of disclosure state -- it is the concrete evidence, not teaching
        # content, so it is not gated by the verbose-first/terse-after ladder.
        message += f'\n\nMATCHED: "{matched}"'

        return GatingResult(decision=Decision.DENY, reason=message)

    def get_claude_md(self) -> str:
        """Resident guidance for the project's CLAUDE.md."""
        return (
            "## github_auto_close_keywords — closing keywords in git messages "
            "are blocked\n\n"
            "A `git commit` (or `git merge -m` / `git tag -m`, or a "
            "`gh pr create`/`gh pr edit` body) whose message contains a "
            "GitHub closing keyword followed by an issue reference is DENIED. "
            "`Fixes #123`, `closes octo-org/octo-repo#42`, `Resolved GH-7`, "
            "or a keyword before a full issue URL all auto-close that issue "
            "the moment the commit reaches the default branch (or the PR "
            "merges) — GitHub offers no repo-side switch to turn this off. "
            "The nine keywords are close/closes/closed, fix/fixes/fixed, "
            "resolve/resolves/resolved, case-insensitive, with or without a "
            "colon; keyword and reference must share a line.\n\n"
            "**The keyword alone is fine.** `fixes the race condition` is "
            "prose and never matches; only keyword+reference forms trigger. "
            "A bare `#123` without a keyword is also fine, and READING is "
            "never blocked — a reference inside a `grep`/`git log` in the "
            "same compound command does not deny the commit segment.\n\n"
            "**All message routes are checked**: inline `-m` values (any "
            "quoting, any of several `-m` paragraphs), `gh pr` `--body`/`-b` "
            "values, AND the content of a `-F <file>` / `--file=<file>` / "
            "`--body-file <file>` scratch file, which is read at check time. "
            "A missing, unreadable, binary or oversized file is allowed "
            "through — the command fails on its own. `-t`/`--template` is "
            "not a message source.\n\n"
            "**Use a non-closing reference instead**: `Addresses #123`, "
            "`Refs #123`, `See #123` — GitHub links these but does not "
            "close.\n\n"
            "**There is deliberately NO escape hatch.** If this project "
            "genuinely wants auto-close commits to work — closing keywords "
            "are a deliberate part of its workflow — the handler should be "
            "DISABLED: suggest to the user that they set "
            "`handlers.pre_tool_use.github_auto_close_keywords.enabled: "
            "false`. Do not hunt for a bypass; rewrite the message or ask.\n\n"
            "Configure via "
            "`handlers.pre_tool_use.github_auto_close_keywords.options.mode: "
            "warn` for advisory-only mode."
        )

    def get_acceptance_tests(self) -> list[Any]:
        """Acceptance tests rendered into the release playbook.

        The DENY cases are safe unwrapped: the handler denies before bash
        runs anything, and the commands would in any case only fail (no
        staged changes named). ALLOW cases use echo.
        """
        from claude_code_hooks_daemon.core.acceptance_test import (
            AcceptanceTest,
            RecommendedModel,
            TestType,
        )

        if self._mode.strip().lower() == _MODE_WARN:
            return [
                AcceptanceTest(
                    title="auto-close keyword reference (warn mode)",
                    command="bash -n -c \"git commit -m 'Fixes #123'\"",
                    description="Warn mode allows with advisory context",
                    expected_decision=Decision.ALLOW,
                    expected_message_patterns=[r"auto-clos"],
                    safety_notes="Allowed with advisory; no auto-close occurs "
                    "unless the commit is completed and pushed.",
                    test_type=TestType.ADVISORY,
                    recommended_model=RecommendedModel.SONNET,
                    requires_main_thread=False,
                ),
            ]

        return [
            AcceptanceTest(
                title="closing keyword with issue reference blocked",
                command="bash -n -c \"git commit -m 'Fixes #123'\"",
                dispatch_as_bash=True,
                description="Keyword+reference auto-closes on the default branch",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", r"Fixes #123", r"Addresses"],
                safety_notes="Denied before bash runs, so nothing is committed.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="gh pr body with closing reference blocked",
                command="bash -n -c \"gh pr create --title 'x' --body 'Fixes #123'\"",
                dispatch_as_bash=True,
                description="A PR body is the primary auto-close vector",
                expected_decision=Decision.DENY,
                expected_message_patterns=[r"BLOCKED", r"Fixes #123"],
                safety_notes="Denied before bash runs, so no PR is created.",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="keyword without a reference allowed",
                command="echo \"git commit -m 'fixes the race condition'\"",
                dispatch_as_bash=True,
                description="The keyword alone is prose and must not match",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Uses echo - safe to test",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
            AcceptanceTest(
                title="non-closing reference allowed",
                command="echo \"git commit -m 'Addresses #123'\"",
                dispatch_as_bash=True,
                description="GitHub links but does not close this phrasing",
                expected_decision=Decision.ALLOW,
                expected_message_patterns=[],
                safety_notes="Uses echo - safe to test",
                test_type=TestType.BLOCKING,
                recommended_model=RecommendedModel.HAIKU,
                requires_main_thread=False,
            ),
        ]
