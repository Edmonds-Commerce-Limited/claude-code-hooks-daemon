# Callout: a `release/*` entry in `protected_names` is redundant

**Plan**: 00665
**Audience**: operators

The v3.79 init template wrote `release/*` into some projects' `branches.protected_names`. From v3.80 that entry is
redundant: the built-in rule already keeps every `release/*` branch until it is merged into the default branch, and the
inventory, the shared delete decision and the cleanup routes now all read the entry that way. It no longer files a
release branch as protected, so a merged `release/<version>` is offered for cleanup exactly as it is without the entry,
and an unmerged one is kept.

- **Nothing breaks and nothing is rewritten.** The upgrade does not edit `.claude/hooks-daemon.yaml`. You may delete the
  `release/*` line from `protected_names` by hand; the other entries (`main`, `master`, `develop`, `trunk`) keep their
  meaning and stay protected for good.
- **Open work.** On the default config an unmerged `release/<version>` counts against `branches.wip.cap` as ordinary open
  work after its authorised creation, until it is merged into the default branch.
- **Reserved-name ledger.** Because a `release/*` name is no longer a protected name, creating one does not write the
  reserved-name ledger entry; the inventory counts the branch directly.
