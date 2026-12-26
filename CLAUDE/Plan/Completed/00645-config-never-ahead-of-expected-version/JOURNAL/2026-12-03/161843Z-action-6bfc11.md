## 16:18 · action · — — Task 1.1 config surface walker; v3.73.1 confirmations

Task 1.1 built test-first: `src/claude_code_hooks_daemon/config/surface.py`
(`build_surface`, `render_surface`) with `tests/unit/config/test_surface.py`
(23 tests, RED on a missing module first). Nothing in the running daemon
imports it yet, so it is inert. No config key was added.

The three "confirm against a real old tag" items were run against v3.73.1:
its `src/` was extracted with `git archive` and its own `Config.model_validate`
and `ConfigValidator.validate` were called on probe documents.

- `branches.home` and `branches.home_commit`: `extra_forbidden`, so a v3.73.x
  pin will not start. v3.73.2 lacks both fields; v3.74.0 has them.
- An unknown handler name passes the models, then `ConfigValidator` reports
  it and the controller runs the daemon in DEGRADED mode. This differs from
  the static read in DESIGN.md. Task 2.1 needs a fourth outcome, and the
  surface needs each event's handler names (new Task 1.1b, registry-derived).
- `schemas/`: absent at v3.73.1. It first ships in v3.75.0, holding three
  CLI-output JSON schemas. No release ships a config schema.
- An unknown top-level block (`scratch`) passes with no message at all.

Split: Task 1.1 shipped the models-only walker. Handler names per event moved
to Task 1.1b, because they come from the handler registry rather than the
models. No handler declares an option schema, so `options` is an open map.
