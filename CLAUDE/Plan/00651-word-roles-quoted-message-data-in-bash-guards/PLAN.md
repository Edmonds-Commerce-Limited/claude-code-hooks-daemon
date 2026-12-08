# Plan 00651: word roles quoted message data in bash guards

**Status**: In Progress
**Created**: 2026-12-08
**Owner**: dev
**Priority**: High
**Recommended Executor**: Opus
**Execution Strategy**: Sub-Agent Orchestration
**GitHub Issue**: #478, #486

## Overview

Guards that judge the TEXT of a Bash command read words inside a quoted message argument as if they were executed. Examples are a `printf '…' | teamchat reply …` body, a `git commit -m` message, and an awk program. The same text then becomes a protected-file mention, a real `cd`/`..` move, or a git sub-command. Downstream seats hit these false denies daily (#478, #486), and this repository reproduced them live.

The fix is one shared classifier, `utils/word_roles.py`. It gives each word of a parsed command a role: EXECUTED, FILE_OPERAND, MESSAGE, NON_PATH or UNKNOWN. UNKNOWN is the default, and a parse failure makes every word UNKNOWN, so each guard keeps judging anything it cannot classify. Guards adopt it one at a time, lowest risk first.

The root causes, helper API, handler survey, test matrix (15 must-ALLOW, 25 must-DENY) and rollout are in [DESIGN.md](DESIGN.md).

## Goals

- Message text in a known message position is no longer judged as a path, a move or a git sub-command.
- A word that is executed, or read as a file, is judged exactly as before. No new false ALLOW.
- One helper shared by every adopting guard, not a per-handler exemption.

## Non-Goals

- The link-index timing flip (DESIGN.md P6 D2). It belongs to Plan 00623, whose open success criterion is that exact over-deny.
- Plan 00616 (#205, a regex token inside an interpreter heredoc). It is the same defect class, tracked there; P5 here may close it, and is cross-checked against it when it lands.
- Relaxing Decision 9 c for `echo`/`printf` messages printed to the terminal or a file (see Decisions).

## Decisions

The design's open questions are settled here as engineering calls, each reversible by a later ruling:

1. **Decision 9 c stands.** A literal protected name inside an `echo`/`printf` message that is printed, not sent to teamchat, still counts as a mention. Only teamchat stdin, git `-m`/`-F` and gh body positions are relaxed. P5 (awk) treats only regex and pattern text as MESSAGE, never a `getline`, `system`, `ARGV` or `ARGC` use. Reason: for a security guard, the conservative choice.
2. **teamchat is a message receiver.** Its message verbs (reply, say, report, thread, ask-human) take text on stdin and post it, per `teamchat help`. They never run or open it, and `--ref` names a repository reference (`path:OWNER/REPO@SHA:PATH`), not a local file.
3. **Bare name only.** `teamchat` is matched as a bare command name. A path to a binary with that basename is not trusted.
4. **Fail closed wins.** Link and move failures keep denying. The module header (secret_file_guard.py, Plan 00483 A1) is corrected to say so, rather than turning these into advisories.
5. **Wrappers stay judged.** `env VAR=x teamchat …` and `sudo … teamchat …` are not receivers in the first phases.

## Tasks

### Phase 0: helper

- [ ] 🔄 **Task 0.1**: `utils/word_roles.py` plus unit tests, covering the whole DESIGN.md matrix at helper level. Add a probe test for each out-of-scope handler. No handler change. Done in PR #502: the helper and its matrix tests. Open: the per-handler probe tests were not written; Task 7.1 depends on them.

### Phase 1: destructive_git and git_stash (#486)

- [x] ✅ **Task 1.1**: `command_position` gains `message_receivers` (default False). destructive_git and git_stash opt in, and the teamchat message verbs become receivers. PR #502; a wrapper named by a path is not a wrapper (security review).

### Phase 2-5: secret_file_guard (#478)

- [x] ✅ **Task 2.1**: message-sink widening, fault A (teamchat stdin, git/gh messages). git and gh message text is relaxed only when every piped stage is a receiver; heredoc and here-string input to teamchat stays on the stricter `message_sink_view` path.
- [ ] ⬜ **Task 3.1**: quote-aware directory walk, fault C (a quoted `cd`, `..` or `[^ ]` is no longer a move). The full DENY set covers real `cd`, `..` and `bash -c 'cd …'`.
- [ ] ⬜ **Task 4.1**: NON_PATH words (a `timeout` duration) are no longer judged as path reads, fault D1.
- [ ] ⬜ **Task 5.1**: awk pattern text as MESSAGE, fault B. `ARGV`/`ARGC` are added to the awk escape markers, which hardens the existing stage check against the bypass found in design.

### Phase 6-7: remaining adopters

- [ ] ⬜ **Task 6.1**: opt the remaining `command_position` users in to `message_receivers`, one per PR, with curl_pipe_shell last.
- [ ] ⬜ **Task 7.1**: sed_blocker, then the path-reading guards, only if their Phase 0 probes show hits.
- [ ] ⬜ **Task 7.2**: retire `blank_leading_cd_operand` (`utils/shell_segmentation.py`, Plan 00650 PR #504) once pipe_blocker, destructive_git and sed_blocker read word roles: the quoted `cd` directory is then a FILE_OPERAND and needs no blanking pass of its own.

## Success Criteria

- [ ] Every live reproduction recorded on #478 and #486 is ALLOWED on main.
- [ ] Every must-DENY shape in DESIGN.md is still DENIED on main.
- [ ] Each phase merged with an independent security review.
- [ ] The fixes are released and leave the pending-release holding area, and #478 and #486 are closed.

## Delivery & Milestones

- Design: DESIGN.md (Opus design agent, 2026-12-08).
