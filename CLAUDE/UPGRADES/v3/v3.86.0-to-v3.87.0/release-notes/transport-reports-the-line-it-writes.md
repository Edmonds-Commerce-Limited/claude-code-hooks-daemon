# Callout: `transport on` and `transport off` say when they wrote the config line

**Plan**: 00672
**Audience**: everyone

When `daemon.transport.relay_enabled` is absent, the command writes it into
`.claude/hooks-daemon.yaml`. It now says so and asks for that change to be committed,
instead of ending with "nothing to do" (#783).
