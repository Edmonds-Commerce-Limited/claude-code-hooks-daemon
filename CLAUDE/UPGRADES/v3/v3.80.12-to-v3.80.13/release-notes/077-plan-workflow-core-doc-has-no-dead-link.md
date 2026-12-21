# Callout: the installed plan workflow document no longer carries a dead link

**Plan**: none (GitHub #916)
**Audience**: client projects

For projects with `plan_workflow.enabled`, especially with a docs directory other than `CLAUDE`: `CLAUDE/core/PlanWorkflow.core.md` linked to `../PlanJournalling.md`. That link resolves only when the core documents sit in `CLAUDE/core/` and the plan directory is `CLAUDE/Plan`, because the core documents are installed under the configured docs directory and `PlanJournalling.md` beside the plan directory. In any other layout, such as a coordination repository with its docs under `CLAUDE/coordination`, the project's docs QA reported the link as dead. The document now names `PlanJournalling.md` and where it is installed as plain text.

A test now checks every markdown template the daemon installs for relative links, using the same link reader docs QA uses, so a link that only works in the daemon's own tree cannot ship again. A link inside a fenced example is not a link and is not checked.
