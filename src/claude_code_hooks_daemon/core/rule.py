"""Rule dataclass and RuleFormatter — single source of truth for handler rules.

Plan 00116, Phase 2 (Tasks 2.1).

A ``Rule`` encodes everything needed to generate:

1. A **CLAUDE.md table row** (terse, always-on — via ``RuleFormatter.table_row``).
2. A **terse reminder** for repeat fires (via ``RuleFormatter.terse``).
3. A **verbose block** for the first fire per session (via ``RuleFormatter.verbose``).
4. An **ALLOW-path advisory** for a call that already ran (via
   ``RuleFormatter.advisory``, Plan 00466 N8) — same rule_id and teaching
   content as ``verbose``, headed "ADVISORY" rather than "BLOCKED" so it
   can never be mistaken for having stopped the call.

All four are rendered from ONE ``Rule`` object so they cannot drift apart.

Design decisions (Plan 00116):
  - Decision A: handler-owned rules via ``Handler.get_rules()``.
  - Decision B: per-rule granularity (e.g. ``destructive_git`` → 9 rules).
  - Decision C: blocking-only rules get the full table + disclosure ladder.
  - Decision D: rule IDs are a public contract; use ``RuleID`` constants.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from claude_code_hooks_daemon.constants.skill_commands import CliCommand
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs

# Pointer suffix injected into terse reminders so agents can fetch full detail.
# It names the CLI verb (Plan 00330: `rule-explain` is a documented capability,
# not a routed skill subcommand), and never slash-command syntax, which Claude
# reads as a bash command (skill_refs QA). The verb comes from CliCommand.
# The wrapper path follows the install mode (issue #147), so the pointer is
# rendered per call: a client install has no project-root ``bin/``.
_EXPLAIN_SUFFIX = "Full detail: {wrapper} {rule_id}"

# A pipe no backslash already escapes.
_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")


def _escape_cell_pipes(text: str) -> str:
    """Escape every bare ``|`` so a GFM table cell cannot be split by it."""
    return _UNESCAPED_PIPE.sub(r"\\|", text)


@dataclass(frozen=True, slots=True)
class Rule:
    """Immutable descriptor for a single blocking rule.

    Attributes:
        rule_id:  Stable public identifier (from ``RuleID`` constants, e.g.
                  ``"R-GIT-RESET-HARD"``).  Appears in CLAUDE.md and block
                  messages.  Renames are a breaking change.
        blocked:  Terse description of what is blocked, including the literal
                  command/pattern (e.g. ``"`git reset --hard`"``).  Must
                  contain the load-bearing literal verbatim so term-set tests
                  can assert no content was lost.
        why:      One-line consequence (e.g. ``"Permanently destroys all
                  uncommitted changes"``).
        fix:      One-line prescribed remedy (e.g. ``"Use `git stash` or ask
                  the user to run manually"``).
        verbose:  Full teaching content for the first-fire block message.
                  Delivered exactly once per rule per session; subsequent fires
                  use the terse reminder.  Must not be empty.
    """

    rule_id: str
    blocked: str
    why: str
    fix: str
    verbose: str


class RuleFormatter:
    """Renders a ``Rule`` into the four canonical text formats.

    All four formats are generated from the same ``Rule`` instance, so they
    cannot drift from one another (Decision D single-source guarantee).

    Formats:
      - ``table_row(rule)``  — a single pipe-delimited markdown table row for
        the always-on CLAUDE.md rule table.
      - ``terse(rule)``      — a short reminder used for repeat block fires
        after the verbose block has already been disclosed this session.
      - ``verbose(rule)``    — the full first-fire block message containing the
        rule_id, blocked literal, and the ``Rule.verbose`` teaching content.
      - ``advisory(rule)``   — the ALLOW-path report for a call that already
        ran: same rule_id and ``Rule.verbose`` content as ``verbose()``, but
        headed "ADVISORY" rather than "BLOCKED" (Plan 00466 N8).
    """

    def table_row(self, rule: Rule) -> str:
        """Render a single markdown table row for the rule.

        Format::

            | R-GIT-RESET-HARD | `git reset --hard` | Permanently destroys... | Use git stash... |

        The row is a single line (no embedded newlines).

        Args:
            rule: The rule to render.

        Every ``|`` inside a cell is escaped as ``\\|``: in GFM a bare pipe
        splits the cell even inside a code span, and the parser drops the
        surplus cells, so the Fix would silently vanish.

        Returns:
            A pipe-delimited markdown table row string (no trailing newline).
        """
        cells = (rule.rule_id, rule.blocked, rule.why, rule.fix)
        return "| " + " | ".join(_escape_cell_pipes(cell) for cell in cells) + " |"

    def terse(self, rule: Rule) -> str:
        """Render a terse reminder for repeat block fires.

        Contains the rule_id, the blocked literal, the one-line fix, and a
        pointer to the on-demand detail command.

        Args:
            rule: The rule to render.

        Returns:
            A compact block message string for repeat fires.
        """
        explain_pointer = _EXPLAIN_SUFFIX.format(
            wrapper=daemon_cli_command_for_docs(CliCommand.EXPLAIN_RULE), rule_id=rule.rule_id
        )
        return (
            f"BLOCKED [{rule.rule_id}]: {rule.blocked} — {rule.why}. "
            f"Fix: {rule.fix}. {explain_pointer}"
        )

    def advisory(self, rule: Rule) -> str:
        """Render `rule` for an ALLOW-path report: no deny headline.

        Plan 00466 N8: a handler whose call already ran -- an `advise`-mode
        result, or a repeat within `block_once` -- must never render the
        same "BLOCKED [rule_id]: ..." headline `verbose()`/`terse()` use for
        a call that was actually stopped. Same rule_id and the same
        ``Rule.verbose`` teaching content, headed "ADVISORY" instead,
        matching the "ADVISORY:" convention several handlers already use
        for their own hand-rolled non-blocking reports.

        Args:
            rule: The rule to render.

        Returns:
            An ALLOW-path report string, never containing "BLOCKED [".
        """
        return f"ADVISORY [{rule.rule_id}]: {rule.blocked}\n\n{rule.verbose}"

    def verbose(self, rule: Rule) -> str:
        """Render the full verbose block for the first fire of this rule.

        Contains the rule_id, blocked literal, and the full ``Rule.verbose``
        teaching content.  Always longer than ``terse()``. The Fix and
        explain-rule footer is NOT part of it: the chain appends that once,
        after whatever text the handler adds below this (Plan 00644), and
        ``explain-rule`` prints this body without a pointer to itself.

        Args:
            rule: The rule to render.

        Returns:
            The complete first-fire block message string.
        """
        return f"{self.headline(rule)}\n\n{rule.verbose}"

    def headline(self, rule: Rule, *, blocked: str | None = None) -> str:
        """Render the one-line ``BLOCKED [rule_id]: blocked`` identifier line.

        A handler whose deny reason is dynamic (it names the offending path,
        the missing job, the command) puts this above its own text, so the ID
        a reader sees is the one ``explain-rule`` resolves (Plan 00484 G5).

        Args:
            rule: The rule to render.
            blocked: Wording for this one deny when the rule's own ``blocked``
                text would misdescribe it (a fail-closed deny filed under the
                rule that would have judged the content). The ID is unchanged.

        Returns:
            The headline, without a trailing newline.
        """
        return f"BLOCKED [{rule.rule_id}]: {blocked or rule.blocked}"

    def with_fix_footer(self, reason: str, rule: Rule) -> str:
        """``reason`` ending with ``Fix: <fix> Full detail: <explain-rule ID>``, once.

        The rule-ID-to-Fix mapping must be reachable from every block message
        (Plan 00644). A reason that already names this rule's explain pointer
        (the ``terse()`` form, or a reason already given this footer) is
        returned unchanged, so applying it twice is harmless.

        Args:
            reason: The block message as the handler wrote it.
            rule: The rule the denial is filed under.

        Returns:
            The message with the footer appended, or unchanged.
        """
        pointer = _EXPLAIN_SUFFIX.format(
            wrapper=daemon_cli_command_for_docs(CliCommand.EXPLAIN_RULE), rule_id=rule.rule_id
        )
        if pointer in reason:
            return reason
        return f"{reason.rstrip()}{_FOOTER_LEAD}{rule.fix}\n{pointer}"

    @staticmethod
    def split_fix_footer(reason: str) -> tuple[str, str]:
        """``(body, footer)``: ``reason`` without, and with only, a trailing Fix footer.

        A reason ``with_fix_footer`` did not end leaves an empty footer. A caller
        that shortens a message (the collect-all excerpt) cuts the body and keeps
        the footer, so the Fix and pointer survive the cut.
        """
        start = reason.rfind(_FOOTER_LEAD)
        if start == -1:
            return reason, ""
        tail = reason[start:]
        last_line = tail.rstrip().rsplit("\n", 1)[-1]
        if not _FOOTER_POINTER_LINE.match(last_line):
            return reason, ""
        return reason[:start], tail


# The Fix footer ``with_fix_footer`` ends a block message with (Plan 00644):
# a blank line, ``Fix: <fix>``, then the explain pointer as the last line.
# Declared below the class so the module head stays as Plan 00116 laid it out.
_FOOTER_LEAD = "\n\nFix: "
_FOOTER_POINTER_LINE = re.compile(r"^Full detail: \S.* R-[A-Z0-9]+(?:-[A-Z0-9]+)*$")
