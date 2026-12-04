# Plan 00647: start never kills a healthy daemon

**Status**: Complete (2026-12-04)
**Created**: 2026-12-04
**Owner**: dev
**Priority**: High
**Recommended Executor**: Sonnet
**Execution Strategy**: Sub-Agent Orchestration
**GitHub Issue**: #382

## Overview

A client seat, running in an LXC as uid 1001, could run nothing at all: every hook call failed. Its checkout held a stale `.claude/hooks-daemon.env` that exported `CLAUDE_HOOKS_SOCKET_PATH` and `CLAUDE_HOOKS_PID_PATH` under another uid's runtime dir (`/run/user/1000`). Only `init.sh` reads that file. A status-line `start` therefore looked for the daemon at the override paths and found nothing. It then ran single-daemon enforcement. Enforcement matches daemons by cmdline and project root, never by socket, and its only exemption is this start's own socket, which was the wrong one. It killed the healthy daemon that `bin/hooks-daemon restart` had started on the real paths. The status line repeats this about every 25 s, so the session never kept a daemon for long.

Plan 00187 solved the same family of problem for `status`, `health` and the other read commands: `_resolve_effective_daemon` reconciles against the daemon's own socket discovery file. That reconcile deliberately honours an env override verbatim, though, and `start` never consults the discovery file at all.

The owner's requirement for this class: a missing or mismatched path must never leave a session unusable. Fail over, warn loudly, and keep the session running.

## Goals

- `start` never kills a daemon of this project that is live and serving, whatever paths this start computed.
- An env override of the socket or PID path that cannot belong to the current user is ignored, with a loud warning naming the variable and where it came from. "Cannot belong" means it sits under another uid's `/run/user/<uid>`, or its directory is not owned by or writable for the current uid. The rule is the same in the bash forwarder (`init.sh`) and the Python CLI (`paths.py`).
- Each behaviour has a test that fails before the fix.

## Non-Goals

- A persistent start and shutdown log (#384).
- Making the relay toggle crash-atomic and surfacing a failure marker (#383).
- The hostname-suffix daemon id changing on a container restore. Goal 1 makes it harmless; renaming the id is out of scope.

## Tasks

### Phase 1: start reconciles before enforcing

- [x] ✅ **Task 1.1**: RED test: `start` with an override socket path, while a healthy daemon of the same project serves the discovery-file socket, must not signal that daemon.
- [x] ✅ **Task 1.2**: `cmd_start` consults the discovery file before `enforce_single_daemon`. When it names a different socket whose sibling PID file is a live daemon of this project, `start` reuses it: it prints a loud split-brain warning naming both paths and exits 0, without enforcing.
- [x] ✅ **Task 1.3**: Defence in depth in `enforce_single_daemon`: spare any daemon whose own published socket answers, not only the one at this start's socket.

### Phase 2: reject an override that is not the current user's

- [x] ✅ **Task 2.1**: RED tests, Python and bash: an override under `/run/user/<other uid>` is ignored with a warning, and the computed or discovered path is used. An override under the current uid's runtime dir is still honoured.
- [x] ✅ **Task 2.2**: Implement it in `paths.py`, where the override is read (`fit_socket_path` / `fit_pid_path` or their callers), and in `init.sh`'s override resolution (around lines 2263-2278).

### Phase 3: ship

- [x] ✅ **Task 3.1**: Release note 165, two independent review rounds, CI green, merged as PR 390 (`b0ed9c487`), #382 closed.

## Success Criteria

- [x] The issue's reproduction, a stale override plus a healthy daemon on the real paths, leaves the healthy daemon running, and the hook still reaches it. Checked live after the merge: `start` with both overrides under `/run/user/41000` printed the split-brain warning, exited 0, and the daemon kept its PID and socket.
- [x] Both RED tests fail on main and pass on the branch (RED runs in both subagent reports).
- [x] The release note is in the pending-release holding area, `CLAUDE/UPGRADES/UNRELEASED/release-notes/`.

## Delivery & Milestones

- PR 390, merge `b0ed9c487`.
