# Callout: a failed relay step makes provision exit non-zero, says why, and a rerun retries it

**Plan**: none (GitHub #968)
**Audience**: operators

During a provision sync the relay binary step could fail with exit 1 and print nothing, provision still exited 0, and a rerun said "already at vX.Y.Z: nothing to do" without retrying the relay. All three are fixed:

- **provision exits 4 when the relay step fails.** The daemon sync or build is kept and the daemon still starts; only the exit status changes, so a script that gates on `provision.sh` now sees the failure. A `--background` sync records itself as `synced` with a detail that the relay step failed. The closing lines name the step and say that running provision again retries it. When an older binary still works, the banners and closing lines say it still serves hooks (not that the relay is "NOT provisioned" or on the slower bash transport) and name `bash .claude/provision.sh` as the fix (`hooks-daemon transport on` only redeploys a missing or defective binary, so it is named only then).
- **The failure names its reason.** The step's stdout and stderr are both in the banner. When the step printed nothing at all, the banner says so and gives the exact `relay_deploy` command to rerun for detail.
- **The relay deploy never exits non-zero silently.** An unexpected error in `python -m claude_code_hooks_daemon.install.relay_deploy` now prints its type, message and traceback to stderr and exits 1 (a new, documented code); the existing codes 0, 2 and 3 are unchanged.
- **A rerun at the same version retries a stale relay.** A successful deploy records the release tag beside the binary (`hooks-relay.version`). `relay_deploy --check --version-tag <tag>` reports a usable binary as stale when it was not deployed for that tag, so provision's already-at-version path retries instead of reporting "nothing to do". The stale answer is its own exit code, 4, distinct from 3 (missing or defective): a stale binary still works. A background sync therefore reports "deployed for another version; a foreground provision updates it" instead of calling the binary unusable. A binary with no marker (deployed before this release) is retried once. A disabled relay, and a project with `relay_source: null` (nothing could redeploy the binary), are not affected.

`install_version.sh` and `upgrade_version.sh` are unchanged in behaviour: they still warn and finish with exit 0, now with the same fuller banner (including the empty-output wording), repeated just before their final exit.
