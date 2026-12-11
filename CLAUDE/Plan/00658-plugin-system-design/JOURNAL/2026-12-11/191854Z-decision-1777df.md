## 19:18 · decision · — — The plan becomes the architecture roadmap; Plan 00659 folded in

PLAN.md is now the owner's single architecture roadmap, "Architecture roadmap: plugins and a Rust core", on the
coordinator's instruction after the owner's 15:45Z and 15:46Z direction. The folder name stays.

- Plan 00659 is folded in and archived as Superseded. Its MEASUREMENTS.md and evidence/ stay in
  `Completed/00659-evidence-based-rust-roadmap/`, and the roadmap links to them there.
- Five phases: 1 measure first (with the relay double-hop as Task 1.1), 2 first-party plugins (DESIGN.md v2),
  3 Rust pure functions that Python handlers offload to, 4 a Rust core grown from the relay, 5 Python leaves the
  core and plugins ship as Rust. Each phase has exit criteria and a "does NOT do" list.
- Plugins come before the Rust core because idle memory is set by imports and the handler build at start, and only
  loading less shrinks it. The plugin API also gets a Rust offload seam, as Plan 00659's verdict task asked.
- The plugin build tasks are renumbered from 3.1-3.6 to 2.6-2.11, and DESIGN.md follows. Tasks 2.1-2.5 keep their
  numbers.
- The recorded forwarder cost is 7.7 ms wall per hook event and about 15 ms per tool call
  (`evidence/forwarder.json`). That differs from the 10-12 ms in the brief, and the roadmap says so.
- Performance Rule 1 is marked superseded by "Rust where it pays, with an honest roadmap". The old text stays visible
  as history.
- Tasks 2.1 (the option) and 2.5 (third-party trust) stay open for the owner's Q15 answers.
