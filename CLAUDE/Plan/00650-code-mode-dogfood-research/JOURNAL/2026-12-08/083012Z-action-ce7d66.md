## 08:30 · action · — — Task 2.2 onFailure block emitted and reconciled

Task 2.2 implemented. `canonical_hook_entry()` now adds `"onFailure": "block"` for
the `pre-tool-use` and `permission-request` forwarders (field name, values and
v2.1.295 floor from vendored hooks.md L487, L973). `validate_settings_hooks`
reports a daemon forwarder for either event whose `onFailure` is missing or not
`"block"`; client hooks sharing the event array are not held to it.

The settings merge needed no code change: MERGE-SPEC makes the forwarder
daemon-owned and rebuilds it from `canonical_hook_entry`, so an old install is
upgraded and a `"continue"` value is overwritten, both reported in
`hooks_refreshed`. The session self-heal (`reconcile_settings_hooks`) still only
adds missing events, so between versions the checker reports, the upgrade fixes.

Also brought into line: `install.py` (`_HOOKS_FAILING_CLOSED`, pinned by new
drift tests) and the `install_version.sh` last-resort heredoc. The tracked
`.claude/settings.json` was regenerated with `hooks-daemon settings-merge` (diff:
two added `onFailure` lines) and a drift test now pins every forwarder in it to
the canonical entry.

No config-changes manifest entry: that schema covers `hooks-daemon.yaml` keys,
not `settings.json`. A release-notes callout was added instead
(`release-notes/001-decision-hooks-fail-closed.md`). It names terminal
`bin/hooks-daemon repair` as recovery, not `!`, because the `!` bypass in Code
Mode is still a Task 1.2 measurement.
