# Callout: a branch-reject reviewer's verdict is no longer withdrawn by the report-size cap

**Plan**: 00665
**Audience**: everyone

A branch-reject reviewer or decider (`hooks-daemon-branch-reject-reviewer`, `hooks-daemon-branch-reject-decider`) whose final reply is longer than the subagent report-size cap is no longer blocked from stopping. Before, the size blocker denied the first stop, and the recorder counted a verdict only from a first, un-blocked stop, so the agent's second stop withdrew the verdict it had given. The reply is now recorded in full from the first stop, and the verdict stands.

Every other agent type is still held to the cap.
