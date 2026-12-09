# Callout: each release records the config keys it accepts

**Plan**: 00645
**Audience**: everyone

The daemon can now describe which config keys, values and handler names a release accepts (its config surface), generated from that release's own models and handler registry. This is the groundwork for refusing a commit that leaves `.claude/hooks-daemon.yaml` using a field the pinned `daemon.expected_version` does not know, the failure that stopped a pinned daemon from starting on its own config. Nothing is enforced by this change alone.
