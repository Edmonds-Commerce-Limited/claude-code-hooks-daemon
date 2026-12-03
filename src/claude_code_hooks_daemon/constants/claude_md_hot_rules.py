"""The shipped hot-rule list for the tiered CLAUDE.md block (Plan 00644).

A hot rule keeps its ``ID: blocked - fix`` line resident in every session; any
other rule is reached through its handler's line, its block message and
``explain-rule``. Frequency is a fact about usage, so the list is DATA: it is
seeded from the rules denied at least ten times in this repository's verdict
log (DESIGN-PROGRESSIVE-DISCLOSURE.md section 2.2), most-denied first, and is
meant to be regenerated at release time from merged ``block-report`` exports.
A project adjusts it with ``claude_md.hot_rules.add`` / ``remove``.
"""

from typing import Final

from claude_code_hooks_daemon.constants.rule_ids import RuleID

HOT_RULE_IDS: Final[tuple[str, ...]] = (
    RuleID.SECRET_BASH_MENTION,
    RuleID.BASH_SAFE_MODE_PRELUDE_MISSING,
    RuleID.FLAGGABLE_CONTENT_CHANNEL,
    RuleID.SED_FILE_MODIFICATION,
    RuleID.PIPE_TO_TAIL,
    RuleID.PIPE_TO_HEAD,
    RuleID.LINT_FAILURE,
    RuleID.SECRET_READ,
    RuleID.GH_PR_VIEW_NO_COMMENTS,
    RuleID.SUBAGENT_CROSS_WORKTREE_WRITE,
    RuleID.SUBAGENT_FULL_QA,
    RuleID.WRITE_OUTSIDE_PROJECT_ROOT,
)
