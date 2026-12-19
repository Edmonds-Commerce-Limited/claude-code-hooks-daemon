# Callout: the upgrade no longer switches on opt-in handlers that did not exist in the version you upgraded from

**Plan**: none (GitHub #897)
**Audience**: operators

When an upgrade restores the opt-in handlers that the v3.68.0 resolution rule would have switched off, it now restores only handlers that existed in the version you upgraded FROM. Before this fix it also wrote `enabled: true` for every opt-in handler added since, including denying guards such as `human_approval_check`, `github_issue_assignment_guard`, `long_running_command_guard`, `subagent_full_qa_blocker` and `write_protected_paths`: upgrading from 3.61 enabled 9 of them and upgrading from 2.27 enabled 19. A handler that did not exist at the FROM version never ran there, so it keeps its shipped default. A new opt-in handler that is not yet recorded in the introduction-release table is never restored.

If you upgraded from a version before 3.68 to any release from 3.70 (where the automatic restore first shipped) up to and including 3.80.6, check which handlers are enabled: look in `.claude/hooks-daemon.yaml` for `enabled: true` blocks you did not write, or run `hooks-daemon handlers`. Delete the block of any handler you did not mean to run (or set `enabled: false`), then restart the daemon. Upgrades from 3.68 or later were not affected.
