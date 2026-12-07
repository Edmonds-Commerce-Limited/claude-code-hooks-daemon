# Callout: groundwork for judging a config against its pinned release

**Plan**: 00645
**Audience**: client projects

- **No behaviour change for any install.** This adds `config/surface.py`, which nothing in the running daemon calls yet. It adds no config key, and the daemon starts exactly as before.
- **What it is.** It records the config keys and values a release's own models accept, as a sorted JSON document called a config surface. Each block is either closed (an unknown key stops the daemon starting) or open (an unknown key is accepted and ignored). Handler blocks, tag filters and every `Literal` or enum value set are included.
- **Why.** A config that uses a key newer than its `daemon.expected_version` pin stops the pinned daemon starting (N798: `branches.home` beside a v3.73.x pin). Later releases in Plan 00645 ship one surface per release and use it to deny such a commit.
- **Checked against v3.73.1:** that release's models reject `branches.home` and `branches.home_commit` as `extra_forbidden`. They accept a top-level block they do not know (for example `scratch`) without any warning. They accept an unknown handler name, which their startup validator then reports, so the daemon runs in degraded mode instead of refusing to start.
