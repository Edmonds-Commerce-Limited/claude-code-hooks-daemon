# Callout: A commit that puts the config ahead of the pinned release is refused

**Plan**: 00672

**Audience**: client projects

**A new guard, `expected_version_commit_gate`, denies a `git commit` that brings a key into `.claude/hooks-daemon.yaml` which the release in `daemon.expected_version` does not start with** (`R-CONFIG-AHEAD-OF-PIN`, Plan 00645). The daemon of every other checkout would stop working with that commit. It is on by default.

When it fires, take the named keys out, or upgrade the project's daemon and commit the new pin together with them. If your config is ahead of its pin already, the guard tells you at the next commit that changes the config, and refuses it only when it brings in a further such key.

To look at any time, run `hooks-daemon config-pin-check`: it names up to ten keys the pinned daemon does not start with, counts the rest, and changes nothing. It exits 0 when there is none, 1 when there are some, and 2 when it cannot tell. A new session, `hooks-daemon check` and a start refused for such a key say the same.

The daemon's own advice respects the pin too: `check-config-migrations` and the notice about `branches.home` say to upgrade the project's daemon first for a key the pinned release does not know.

An install or upgrade that cannot record the new version, and would leave the config ahead of the old one, now stops. An upgrade normally asks before it deploys anything and then keeps the installed version; without a usable Python environment it stops only at the end, with the new version installed. An install from a branch only prints the notice.

A project without `daemon.expected_version` is not judged. A pin this daemon knows nothing about is allowed with a note.
