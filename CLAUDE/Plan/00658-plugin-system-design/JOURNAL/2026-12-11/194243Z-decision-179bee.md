## 19:42 · decision · — — Relay-direct design approved with rulings

The coordinator approved DESIGN-relay-direct.md and answered its open questions.

1. **Daemon start:** stays in bash, reached through the relay's existing `--fallback`. No `--start` mode unless a measurement says otherwise.
2. **Hosts with no relay binary:** accept the extra `sh` per call. Measure it, state it in the release note, and never vary settings.json by host.
3. **Hostname:** read `/proc/sys/kernel/hostname` first, then `HOSTNAME`, then `localhost`.
   - A silent permanent fallback would hide the lost win, so the daemon must show in `status` the share of calls that arrive through the forwarder.
   - The mismatch case gets a test.
4. **Plan 00652 H3:** restate the bar to the measured one, at least 5 ms wall p50 and 5 ms CPU p50, with the reason and the 7.4 ms measurement beside it.
5. **Exec form:** stays rejected. Revisit it only if `sh` costs more than 2 ms by measurement.
6. **Where it ships:** under Plan 00652 Task 2.3, and 00658 links to it.

**Build:** after the config cache (hot spot 2), test-first. Release N recognises both command forms and N+1 emits the new one. An independent review follows. The branch waits for a free slot after the release.
