# Callout: install.sh creates a missing .claude directory

**Plan**: 00474
**Audience**: client projects

`install.sh` now creates `.claude/` itself in a fresh git repository instead of aborting with "No .claude directory found", so the manual `mkdir .claude` workaround can go (reported as issue #396). LLM-INSTALL.md also documents `HANDLER_PROFILE` (reported as issue #398) and no longer has clients copy the daemon's own PlanWorkflow.md (reported as issue #397).
