# Design note: calling the relay directly from the hook entry (Task 1.1)

Roadmap Task 1.1, also tracked as Plan 00652 Task 2.3 (H3). Design only; nothing here is built. Citations are
`file:line` at commit `ecae0f8f6`.

**The cost being removed.** Phase 1 measured the bash forwarder hop in front of the relay at about **7.4 ms of wall
time (p50, interleaved) and 7.3 ms of client CPU per event**: forwarder-then-relay p50 22.7 ms against relay-direct
15.3 ms, client CPU 8.68 ms against 1.40 ms
([261211-phase1-measurements.md](subagent-reports/261211-phase1-measurements.md) §2 and line 125).

**The key finding that shapes this design.** The relay already exists and already sits behind the forwarder: the
forwarder's generated guard execs it (`.claude/hooks/pre-tool-use:18-60`), and the relay already hands the call back to
the forwarder when the daemon is down (`relay/hooks_relay.rs:196-214`, `:836-852`). So the change is mostly about
**where the socket path is worked out** and **what the settings command looks like**. The daemon start-up logic does
not have to move (see §3).

## 1. Today: what the forwarder does, and where each job would go

Hook command today: `bash "$CLAUDE_PROJECT_DIR"/.claude/hooks/<bash_key>` (`install.py:800-815`,
`src/claude_code_hooks_daemon/utils/hook_registration.py:420`). Relay argv: `hooks-relay <socket> [--fallback <script>] [--timeout-ms <n>] [--no-fallback]` (`relay/hooks_relay.rs:46-56`, `:152-191`).

| Responsibility                                                                                                | Where it lives today                                                                      | Where it goes                                                                                                                    |
| ------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| Find the checkout root from `BASH_SOURCE`, so one guard serves one checkout                                   | `forwarder_generator.py:308-334`; `pre-tool-use:19-21`                                    | Relay, from `CLAUDE_PROJECT_DIR` (the same value: the command is anchored on it)                                                 |
| Untracked dir: `untracked` (self-install) or `.claude/hooks-daemon/untracked` (client)                        | Baked at generation, `forwarder_generator.py:288-305`                                     | Baked into the settings command as an argument (§2)                                                                              |
| Hostname suffix: `$HOSTNAME`, spaces to `-`, lowercased with builtins                                         | `forwarder_generator.py:337-358`; init.sh twin `init.sh:2159-2181`                        | Relay: `HOSTNAME` env, else `/proc/sys/kernel/hostname`, else `localhost` (open question Q3)                                     |
| Events dir: `HOOKS_DAEMON_EVENTS_DIR`, else `events-<host>`, else the location file if it names this checkout | `forwarder_generator.py:359-371`                                                          | Relay (plain std file reads)                                                                                                     |
| Relay binary: `HOOKS_DAEMON_RELAY_BINARY` or `transport.relay_binary`, else `<untracked>/bin/hooks-relay`     | `forwarder_generator.py:282`, `:444`; `relay_deploy.py:127-138`                           | Settings command (§2)                                                                                                            |
| Binary sanity: `-x`, `-f`, ELF or `#!` magic; `execfail` so a failed exec falls through                       | `pre-tool-use:40-56`                                                                      | Settings command's can't-start check (§4); wrong-arch is already refused at deploy, `relay_deploy.py:166-189`, `:340`            |
| `HOOKS_DAEMON_RELAY_UNUSED` when a daemon listens but the relay can't run                                     | `pre-tool-use:57`; read at `init.sh:131-132`                                              | Settings command sets it on the fallback branch (§4)                                                                             |
| `HOOKS_DAEMON_RELAY_DAEMON_ROOT` for the recovery advice                                                      | `forwarder_generator.py:463-476`                                                          | Relay derives it (untracked dir's parent), env still wins                                                                        |
| Per-event client wait: `max(transport.timeout_seconds, EVENT_CLIENT_WAIT)`, capped at 45 s                    | `forwarder_generator.py:428-433`; `constants/timeout.py:367-372`; cap `hooks_relay.rs:77` | Baked as `--timeout-ms` in the settings command, as now                                                                          |
| Skip the relay when the socket is absent (daemon down)                                                        | `pre-tool-use:40`                                                                         | Dropped: the relay's connect failure execs the fallback with stdin unread (`hooks_relay.rs:207-214`); costs one failed `connect` |
| `init.sh` parse guard                                                                                         | `pre-tool-use:61-71`, `forwarder_generator.py:224-286`                                    | Stays in the forwarder. The relay path never sources `init.sh` today either                                                      |
| Daemon start: `ensure_daemon` (venv and python resolution, `hooks-daemon.env`, CI passthrough, diagnoses)     | `init.sh:3654-3811`, `:1925-1978`, `:2112-2130`                                           | Stays in bash, reached through `--fallback` (§3)                                                                                 |
| Vanished-daemon resend                                                                                        | `init.sh:3834-3854`                                                                       | Stays in bash (relay hand-off path)                                                                                              |
| Fail-closed PreToolUse on a mid-exchange failure, with hand-off to the forwarder's carve-out                  | `hooks_relay.rs:11-29`, `:678-806`, `:968-976`                                            | Unchanged; already in the relay                                                                                                  |
| Fail-open `{}` exit 0 for every other event after stdin is read                                               | `hooks_relay.rs:30-37`, `:49-50`                                                          | Unchanged                                                                                                                        |
| Error JSON on stdout (`emit_hook_error`), messages for each diagnosis                                         | `init.sh:1285-1950`                                                                       | Stays in bash (fallback only)                                                                                                    |
| Stop and SubagentStop: `decision=block` turned into exit 2 and stderr                                         | `stop:20`, `:43`; `init.sh:4768-4800`                                                     | **Not moved.** These keep the bash command (§7)                                                                                  |
| WorktreeCreate and StatusLine: raw stdout value, never JSON                                                   | `worktree-create:38-45`; `forwarder_generator.py:149-221`                                 | **Not moved.** Same reason (§7)                                                                                                  |

Which events are eligible is already typed in one place: `EventIDMeta.relay_eligible`
(`constants/events.py:172-186`), consumed as `RELAY_EXCLUDED_EVENT_FILE_NAMES` (`forwarder_generator.py:78-92`). Today
that excludes Stop, SubagentStop, WorktreeCreate and StatusLine; every other wired event has the guard.

## 2. The proposed hook command

**New relay mode, additive:** `hooks-relay --event <bash_key> --untracked <rel> --fallback <script> --timeout-ms <n>`.
With `--event`, the relay works out `<socket>` itself, using the rules in §1 rows 1-4. That puts the socket path
discovery into Rust as file reads and string work only. The positional `<socket>` form stays for the forwarder guard
and the tests. `is_pre_tool_use_socket` (`hooks_relay.rs:222-224`) keeps working, because the derived path still ends
in `pre-tool-use.sock`.

**Command form: shell form with a can't-start fallback** (recommended), for example for PreToolUse in a client
install:

```text
R="${HOOKS_DAEMON_RELAY_BINARY:-$CLAUDE_PROJECT_DIR/.claude/hooks-daemon/untracked/bin/hooks-relay}"
"$R" --event pre-tool-use --untracked .claude/hooks-daemon/untracked \
  --fallback "$CLAUDE_PROJECT_DIR/.claude/hooks/pre-tool-use" --timeout-ms 30000
rc=$?; case $rc in 13|126|127) HOOKS_DAEMON_RELAY_UNUSED="$R" exec bash "$CLAUDE_PROJECT_DIR/.claude/hooks/pre-tool-use" --no-relay;; esac; exit $rc
```

This is written as one line in `settings.json`. Exit codes 126 and 127 mean the binary never ran, and 13 is a usage
error from an older binary that does not know `--event`. That check happens in `parse_args`, before `connect`
(`hooks_relay.rs:902-907`). In all three cases stdin is still unread, so the bash forwarder is a complete substitute.
The relay itself never exits 126 or 127 (`hooks_relay.rs:88-91`).

**Where the binary lives.** It stays at the deployed path, `<untracked>/bin/hooks-relay`
(`relay_deploy.py:127-138`). The path never contains a version, so an upgrade replaces the file and leaves
`settings.json` alone. No absolute path is written: `$CLAUDE_PROJECT_DIR` anchors it. That matters because
`settings.json` is tracked, and Plan 00609 forbids machine-specific paths. The untracked dir is spelled relative,
exactly as the guard spells it today (`forwarder_generator.py:288-305`).

**Exec form (`args`, no shell) is the faster alternative, and it is rejected as the default.** Exec form needs
Claude Code v2.1.139 or later (`remote-docs/.../changelog.md:11209`). It substitutes `${CLAUDE_PROJECT_DIR}` into
`command` and `args` (`hooks.md:507`). But when the binary is missing, that is a "can't start" failure
(`hooks.md:1029-1031`). With `onFailure: block` on PreToolUse, that blocks **every** tool call, including the repair
command. Without it, the call runs unguarded. A fresh clone of a tracked `settings.json` has no binary under the
gitignored `untracked/`, so this would be the normal state on first open. The `sh -c` it would save is measured as
part of §6.

**Generated from one source.** `HOOK_COMMAND_TEMPLATE` (`hook_registration.py:420`) becomes a function of
(event meta, install mode, transport config). It returns the relay form for relay-eligible events when
`transport.relay_enabled` is set, and the bash form otherwise. `install.py`'s `_hook_cmd` (`install.py:800-801`) is
pinned to it by the existing drift test.

## 3. Missing daemon: the start-up does NOT move into the relay

The brief asked for the start-up (spawn, lock, wait) to move into the relay. **This note recommends keeping it in
bash**, for three reasons:

- **The relay already reaches it at almost no cost.** With no daemon, the socket is absent, `connect` fails, and the
  relay execs `bash <forwarder> --no-relay` with stdin untouched (`hooks_relay.rs:196-214`). From there the forwarder
  runs `ensure_daemon` exactly as it does today (`pre-tool-use:75`). That is one wasted `connect`, and only on the
  cold path.
- **`ensure_daemon` is policy, not transport.** It covers venv and python resolution, `hooks-daemon.env`, the
  self-install detection, CI passthrough and enforcement, the version-mismatch, venv-missing and not-installed
  diagnoses, the venv self-heal, the start deadline of 15 s, and the PID-proof checks (`init.sh:3654-3811`,
  `:1925-1978`, `:2411`, `:2551-2740`). The relay's audit contract is "never starts the daemon, never retries"
  (`hooks_relay.rs:11-13`, `:38-40`). Porting this code would break that contract and fork the logic.
- **The fail modes stay exactly as they are.** Fail-closed (`onFailure: block`) still applies to PreToolUse and
  PermissionRequest; that is the settings field, not the transport. Diagnosis JSON is still printed by
  `emit_hook_error`.

If a later measurement shows the cold path matters, a narrow `--start` could spawn `bin/hooks-daemon start` under the
existing start lock and wait on the socket. That is a separate decision, Q1.

## 4. Fallback when the relay can't run

The bash forwarder **stays**, and it is the fallback entry for both kinds of failure:

- **Can't start** (missing, not executable, wrong arch, or an old binary without `--event`): the `case` in the settings
  command execs the forwarder with `--no-relay` and `HOOKS_DAEMON_RELAY_UNUSED` set. The daemon then warns on the
  answer, as it does today (`init.sh:131-132`; `daemon/relay_unused_warning.py:83`).
- **Connect failure** (daemon down, or a stale socket): the relay's own `--fallback` exec (`hooks_relay.rs:207-214`).
- **Mid-exchange failure:** unchanged. PreToolUse is handed whole to the forwarder (`judge_via_fallback`,
  `hooks_relay.rs:678-806`); other events fail open.

The forwarder keeps its own guard. With `--no-relay` it skips the guard (`pre-tool-use:20`), so there is no loop. An
old `settings.json` still calling the forwarder directly also keeps working (§5).

Repair is still the deployer's job: the SessionStart checker and the start-time repair notice an unusable binary and
redeploy it (`handlers/session_start/relay_binary_checker.py`; `install/relay_repair.py:392-424`). No staleness check
is added at hook time. Staleness is a property of the deploy (the digest marker, `relay_deploy.py:264-272`), and
checking it on every call would put back the cost this change removes.

## 5. Upgrade path for installed projects

- **Recognising the new command:** three places treat a hook command as daemon-owned only on an exact or shaped match,
  and each must accept BOTH forms:

  - the merge's `_CANONICAL_COMMANDS` (`install/settings_merge.py:88-91`);
  - the registration validator, which today requires `bash ` at the start and `/.claude/hooks/<key>` at the end
    (`hook_registration.py:371-391`);
  - the legacy migrator (`utils/hook_command_migration.py:76-128`).

  If any one of them misses the new form, it reads the command as a client hook. It then preserves it and adds a
  bash entry beside it, so the event is judged twice.

- **Rewrite:** `upgrade` and `repair` go through `run_settings_merge` (`settings_merge.py:529`). It replaces a
  daemon-owned command with the current canonical form for the config, keeps the backup it already writes, and
  reports the change.

- **Order across releases (rollback safety):** release N teaches all three places to recognise the relay form, and
  still emits the bash form. Release N+1 emits the relay form. A rollback from N+1 to N then rewrites the commands back
  to bash. A rollback to anything older than N would leave the event judged twice, so N's notes must say so.

- **Mixed versions:**

  - New daemon with old settings: works. The forwarder guard execs the relay, exactly as today.
  - Old binary with new settings: exit 13 sends the call to the bash forwarder, which costs the hop but is correct.
  - New settings with an old `init.sh`: fine, because the forwarder is still called with the same argv.

- **No relay binary for the arch** (macOS, or anything other than Linux x86_64 or aarch64, `relay_deploy.py:52-53`,
  `:327-337`): exit 127 sends every call to the bash forwarder. The cost is one extra `sh` on top of today's path, and
  it must be measured. `settings.json` is tracked and shared across hosts, so the command cannot vary by host (Q2).

## 6. Testing and acceptance

- **Parity:** for every relay-eligible event, send the same captured payload (reuse
  `tests/integration/test_relay_event_socket_real_payloads.py`) through (a) the bash command and (b) the new command,
  run with `sh -c` as Claude Code runs it (`hooks.md:509`). Assert the same stdout bytes, the same exit code, and the
  same daemon-side decision. Do this for allow, deny, and a context answer on PreToolUse.
- **Fallback matrix**, each through the real settings command: a missing binary, a non-executable one, a wrong-arch
  ELF, an old binary that rejects `--event` (exit 13), no daemon (cold start through `ensure_daemon`), a vanished
  daemon, a timeout mid-exchange, and an empty response on PreToolUse. Extend `relay/test_relay.py`,
  `tests/integration/test_relay_guard_fail_open.py` and `test_relay_guard_foreign_checkout.py`.
- **Socket discovery parity:** for the same environment, the relay's derived path must equal the bash guard's
  `_rl_sock`. Cover an uppercase or spaced hostname, `HOOKS_DAEMON_EVENTS_DIR`, a location file for this checkout and
  one for another checkout, and both install modes.
- **Settings:** the merge, the validator and the migrator all accept both forms; an upgrade rewrites them; a downgrade
  to N rewrites them back; and nothing ends up registered twice.
- **The win:** re-run `evidence/phase1/phase1_bench.py` with a fourth path, "settings command", that runs the exact
  `settings.json` string through `sh -c`. Run it interleaved against today's command (also through `sh -c`, which the
  Phase 1 forwarder row did not include). Report wall p50 and p95 and client CPU p50, on both `/bin/sh` = dash and
  bash. **Acceptance:** wall p50 down by at least 5 ms and client CPU p50 down by at least 5 ms per event, on PreToolUse
  with a Read payload. 00652 H3's "at least 8 ms" exceeds the 7.4 ms measured for the whole hop (Q4).

## 7. What this does NOT do

- No daemon change, no protocol or framing change, and no change to the per-event sockets.
- No change to Stop, SubagentStop, WorktreeCreate or StatusLine. Moving them would mean parsing JSON in the relay,
  which its contract forbids (`hooks_relay.rs:11-13`; `constants/events.py:172-186`). They keep the bash command.
- No port of `ensure_daemon`, the venv logic, the diagnoses or `emit_hook_error`.
- No new fail-open path: every relay outcome either matches today's or hands the call to the forwarder.
- No new platform: hosts without a relay binary keep the bash path.

## 8. Open questions for the coordinator

1. **The cold path:** keep the daemon start-up in bash, reached through `--fallback` (recommended), or add a narrow
   relay `--start`?
2. **Hosts without a relay binary:** accept one extra `sh` per call on macOS and other unsupported hosts, or let the
   installer emit the plain bash form when no host in the project can run the relay? Which installer can know that,
   given `settings.json` is shared?
3. **Hostname source:** the relay cannot call `gethostname` with std alone. Is `HOSTNAME`, then
   `/proc/sys/kernel/hostname`, then `localhost` acceptable, given the daemon uses `socket.gethostname()`? A mismatch
   only costs a fallback, never a wrong answer.
4. **The 00652 H3 acceptance bar:** "at least 8 ms" is above the 7.4 ms measured for the whole hop. Restate it as
   "at least 5 ms of wall p50 and 5 ms of CPU", or keep 8 ms and treat H3 as not met?
5. **Exec form:** if the shell form's `sh` costs more than about 2 ms on bash-as-`sh` hosts such as Fedora, is exec
   form with a committed stub binary worth a follow-up, or should it stay rejected?
6. **Which plan ships it:** 00652 Task 2.3 owns the fix, and this note is its design. Confirm it lands there and not
   in 00658.
